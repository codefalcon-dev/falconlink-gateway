# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Local pooled-only gateway. The node chooses transactions, the pool supplies payouts."""

import argparse
import asyncio
import ipaddress
import json
import logging
import math
from copy import copy
import re
import secrets
import struct
import time
import webbrowser
from collections import deque
from pathlib import Path
from struct import pack

import requests

from . import __version__, merged
from .difficulty import fixed_request, settings, threshold, MAXIMUM
from .notifications import BlockFeed
from .outbox import Outbox, drain
from .ui import SOLO_PORTS, SURGE_PORTS, payout_endpoint, POOL_PRESETS, LEGACY_XBT_MERGED, dashboard, save
from .wire import Channel, check
from .work import (
    CHECKPOINTS,
    GENESIS,
    PROFILES,
    ClassicJob,
    Job,
    parse_config,
    rules,
    share_unit, wire_scale, wire_unit,
    split,
    validate_algorithm,
    validation,
)

logger = logging.getLogger(__name__)


def sia(s):
    if len(s) == 8:
        return pack("<II", int(s, 16), 0)
    check(len(s) == 16)
    return bytes.fromhex(s)


def write(writer, **message):
    writer.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")


class Hashrate:
    """Accepted work per second, bounded to one bucket per second."""

    def __init__(self):
        self.start = time.monotonic()
        self.samples = deque()
        self.total = 0

    def trim(self, now):
        while self.samples and self.samples[0][0] <= int(now) - 600:
            self.total -= self.samples.popleft()[1]

    def add(self, hashes):
        now = time.monotonic()
        self.trim(now)
        if not self.samples or self.samples[-1][0] != int(now):
            self.samples.append([int(now), 0])
        self.samples[-1][1] += hashes
        self.total += hashes

    def rate(self):
        now = time.monotonic()
        self.trim(now)
        return self.total / max(1, min(600, now - self.start))


class VarDiff:
    """One miner per controller. Target about one accepted share every 10 seconds."""

    def __init__(self, floor, *, initial=None, minimum=None, fixed=None, coin="xbt"):
        self.floor = floor  # upstream minimum exponent
        self.minimum = (1 << floor) if minimum is None else minimum
        self.value = fixed or initial or self.minimum
        self.fixed = fixed
        self.unit = share_unit(coin)
        self.scale = wire_scale(coin)
        self.start = time.monotonic()
        self.work = 0
        self.jobs = {}
        self.seen = {}
        self.local = {}

    def assign(self, job, active):
        now = time.monotonic()
        elapsed = now - self.start
        if self.fixed is None and (elapsed >= 90 or (elapsed >= 30 and self.work >= 12 * self.value)):
            shares = self.work / self.value
            if shares * 6 > elapsed:
                self.value = min(MAXIMUM, round(self.value * 2, 4))
            elif shares * 16 < elapsed:
                self.value = max(self.minimum, round(self.value / 2, 4))
            self.start, self.work = now, 0
        # Never filter out a network winner, including a merged child block.
        hardest = max(job.target, job.aux.target if getattr(job, "aux", None) else 0)
        ceiling = max(1, self.unit // (hardest + 1))
        if self.fixed is None:
            self.value = max(self.minimum, min(self.value, ceiling))
        local = min(self.value, ceiling)
        # Upstream pays only for the committed power of two. For fractional
        # or intermediate targets, forward the subset meeting that harder target.
        self.exp = max(self.floor, job.exp, (math.ceil(round(local * self.scale, 6)) - 1).bit_length())
        if getattr(job, "aux", None):
            max_exp = max(job.exp, ceiling.bit_length() - 1)
            self.exp = min(self.exp, max_exp)
            local = min(local, 1 << self.exp)
        self.local = {i: v for i, v in self.local.items() if i in active}
        self.seen = {i: v for i, v in self.seen.items() if i in active}
        self.local[job.index] = local
        self.jobs = {i: j for i, j in self.jobs.items() if i in active}
        variant = job.with_exponent(self.exp)
        if local != (1 << self.exp) / self.scale:
            variant = copy(variant)
            variant.local_target = threshold(self.unit, local)
        self.jobs[job.index] = variant
        return variant


def merged_enabled(coin, pool):
    return coin in ("xbt", "xbtc") and reports_enabled(coin, pool)


def reports_enabled(coin, pool):
    preset = POOL_PRESETS.get(coin)
    if not preset or pool.get("pool_pubkey") != preset["pool_pubkey"] or pool.get("pool_port") not in (
        preset["pool_port"], SURGE_PORTS[coin], SOLO_PORTS[coin]
    ):
        return False
    host = pool.get("pool_host")
    if host == preset["pool_host"]:
        return True
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(net) for net in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"
    ))


def node_software(info):
    """Only display product/version pairs, not custom agent comments or RPC metadata."""
    agent = info.get("subversion") if isinstance(info, dict) else None
    if not isinstance(agent, str):
        return None
    parts = []
    for component in agent.strip("/").split("/"):
        product = component.partition("(")[0]
        if not re.fullmatch(r"[A-Za-z0-9._+-]{1,32}:[0-9][A-Za-z0-9._+-]{0,39}", product):
            break
        parts.append(product.replace(":", " "))
        if len(parts) == 4:
            break
    return " · ".join(parts) or None


class Gateway:
    def __init__(self, config):
        self.coin = config["mining"].get("coin", "xbt").lower()
        # Upgrade only the retired, pinned CodeFalcon endpoint. Keep LAN routing
        # and the on-disk config intact so an installation can be rolled back.
        link = config.get("falconlink", {})
        keys = ("pool_port", "pool_pubkey")
        if self.coin == "xbt" and all(link.get(k) == LEGACY_XBT_MERGED[k] for k in keys):
            config = dict(config, falconlink={**link, **{k: POOL_PRESETS["xbt"][k] for k in keys}})
        self.blake = PROFILES[self.coin] == "BLAKE2b"
        self.payout_mode = config["mining"].get("payout_mode", "tides")
        check(self.payout_mode in ("tides", "surge", "solo"))
        self.solo_script = None
        if "falconlink" in config:
            config = dict(config, falconlink=payout_endpoint(self.coin, self.payout_mode, config["falconlink"]))
        self.cfg = config
        self.miner_tag = config["mining"].get("miner_tag", "FalconLink")
        check(re.fullmatch(r"[ -~]{0,32}", self.miner_tag))
        self.aux_wallet = config["mining"].get("esf_address", "")
        self.node_versions = {}
        self.aux_link = None
        if self.aux_wallet:
            check(merged_enabled(self.coin, config["falconlink"]))
        self.wallet = config["mining"]["pool_address"]
        self.workers = {}
        self.subscribers = set()
        self.listener = None
        self.listener_error = ""
        self.last_miner_event = ""
        self.last_miner_time = None
        self.clients = {}
        self.hashrate = Hashrate()
        self.client_rates = {}
        self.vardiff = {}
        self.jobs = {}
        self.pending = {}
        self.reports = {}
        self.share_stats = {
            k: [0, 0]
            for k in ("local_ok", "local_bad", "pool_ok", "pool_bad", "unconfirmed")
        }
        self.counters = {"accepted": 0, "rejected": 0, "submitted": 0}
        self.feed = BlockFeed(config.get("bitcoind", {}))
        self.refresh = self.feed.wake
        self.esf_feed = BlockFeed(config.get("esf_node", {}))
        self.index = secrets.randbelow(255)
        self.channel = None
        self.native = False
        self.recovery = False
        self.outbox = None
        self.pool_config = None
        self.addresses = {}
        self.esf_addresses = {}
        self.difficulty, self.minimum_difficulty = settings(self.coin, config.get("stratum", {}))

    async def resolve_addresses(self, job, *, auxiliary=False):
        cache = self.esf_addresses if auxiliary else self.addresses
        from .local_esf import payout_address
        for payout in job.payouts:
            script = payout["script"]
            if script in cache:
                continue
            try:
                if auxiliary or self.coin == "esf":
                    address = payout_address(script)
                else:
                    decoded = await self.call("decodescript", script)
                    addresses = decoded.get("addresses", [])
                    address = decoded.get("address") or (
                        addresses[0] if len(addresses) == 1 else None
                    )
                if address:
                    if len(cache) >= 2048:
                        cache.pop(next(iter(cache)))
                    cache[script] = address
            except (
                ValueError,
                requests.RequestException,
                OSError,
                AttributeError,
                TypeError,
            ):
                return

    def rpc(self, method, *params, section="bitcoind"):
        node = self.cfg[section]
        response = requests.post(
            node["rpcurl"],
            auth=(node["rpcuser"], node["rpcpassword"]),
            json={"method": method, "params": params, "id": 1},
            timeout=(3, 8),
            allow_redirects=False,
        )
        response.raise_for_status()
        result = response.json()
        check(not result.get("error"))
        return result["result"]

    async def call(self, *args):
        return await asyncio.to_thread(self.rpc, *args)

    async def watch_node_version(self, section):
        while True:
            try:
                info = await asyncio.to_thread(self.rpc, "getnetworkinfo", section=section)
                version = node_software(info)
            except Exception:  # Optional metadata must never cancel the mining task group.
                version = None
            self.node_versions[section] = version
            await asyncio.sleep(300 if version else 60)

    async def read_pool(self):
        while True:
            cmd, data = await asyncio.wait_for(self.channel.receive(), 90)
            if cmd == 1:
                continue
            check(cmd == 5 and data)
            if data[0] == 249:
                self.refresh.set()
                # Our server answers a stale offer with F9 *instead* of a split.
                # DATUM may send unsolicited refreshes; leave its pending reply alone.
                pending = getattr(self, "allocation", None)
                if self.native and pending is not None and not pending.done():
                    pending.set_result(None)
            elif data[0] == 17:
                if hasattr(self, "allocation") and not self.allocation.done():
                    self.allocation.set_result(data)
            elif data[0] == 80:
                await self.channel.send(
                    validation(data, self.jobs, self.channel.validation_key)
                )
            elif data[0] == 143:
                key = (data[9], data[4:8])
                result = self.pending.get(key)
                if result and not result.done():
                    if data[1] != 80:
                        logger.info(
                            "Pool rejected job %d (code %d)",
                            data[9],
                            int.from_bytes(data[2:4], "little"),
                        )
                    result.set_result(data[1] == 80)
            elif data[0] == 100 and self.recovery:
                check(len(data) == 33)
                await asyncio.to_thread(self.outbox.ack, data[1:])
                logger.info("Pool confirmed recovered block %s", data[1:].hex())
            elif data[0] == 153:
                raise ConnectionError("Configuration changed")

    async def templates(self):
        while True:
            self.refresh.clear()
            template = await self.call("getblocktemplate", {"rules": rules(self.coin)})
            validate_algorithm(self.coin, template)
            value = template["coinbasevalue"]
            prev = bytes.fromhex(template["previousblockhash"])[::-1]
            clean = not self.jobs or self.jobs[self.index].prev != prev
            if clean:
                self.jobs.clear()
            self.allocation = asyncio.get_running_loop().create_future()
            await self.channel.send(b"\x10" + pack("<Q", value) + prev + b"\xfe")
            reply = await asyncio.wait_for(self.allocation, 10)
            if reply is None:
                logger.info(
                    "Chain tips differ; retrying template on the same connection"
                )
                await asyncio.sleep(0.5)
                continue
            allocation = split(reply, value)
            if self.payout_mode == "solo":
                check(allocation[1] == [(value - value // 100, self.solo_script)])
            ticket = reply[13 + int.from_bytes(reply[9:13], "little"):] if self.recovery else b""
            check(not self.recovery or len(ticket) >= 64)
            index = (self.index + 1) % 255
            args = (template, self.settings, allocation, index)
            aux = self.aux_link.current() if self.aux_link else None
            if aux and (template["version"] & 256 or aux.target >= (1 << (224 - self.settings[3]))):
                aux = None  # Never advertise an ESF target easier than the miner threshold.
            # An incompatible local node must not take primary mining down.
            for candidate in ((aux, None) if aux else (None,)):
                job = Job(*args, ticket=ticket, aux=candidate) if self.blake else ClassicJob(*args, self.coin, ticket=ticket)
                # Check the assembled template without broadcasting or doing any mining.
                _, header = job.proof(
                    bytes(12),
                    bytes(8) if self.blake else struct.pack("<I", template["curtime"]),
                    bytes(8 if self.blake else 4),
                )
                verdict = await self.call(
                    "getblocktemplate",
                    {
                        "mode": "proposal",
                        "rules": rules(self.coin),
                        "data": job.block(header).hex(),
                    },
                )
                if verdict is None:
                    break
                if candidate:
                    logger.warning("Merged proposal refused; retrying primary only")
            check(verdict is None)
            self.index = index
            job.created = int(time.time())
            self.jobs[index] = job
            while len(self.jobs) > 8:
                del self.jobs[next(iter(self.jobs))]
            for writer in list(self.subscribers):
                self.notify(writer, clean)
            self.new_payouts.set()
            logger.info(
                "FalconLink ready · %s #%d", self.coin.upper(), template["height"]
            )
            for _ in range(15):
                try:
                    await asyncio.wait_for(self.refresh.wait(), 1)
                    break
                except TimeoutError:
                    if await self.call("getbestblockhash") != template["previousblockhash"]:
                        break

    def notify(self, writer, clean):
        if self.index in self.jobs:
            job = self.jobs[self.index]
            client = self.clients[writer]
            sid = client["id"]
            fixed = client.get("fixed")
            control = self.vardiff.get(sid)
            if control is None or control.fixed != fixed or control.floor != job.exp:
                control = self.vardiff[sid] = VarDiff(
                    job.exp, initial=self.difficulty, minimum=self.minimum_difficulty,
                    fixed=fixed, coin=self.coin,
                )
            job = control.assign(job, self.jobs)
            client["difficulty"] = control.local[job.index]
            client["pool_difficulty"] = (1 << job.exp) / wire_scale(self.coin)
            client["diff_mode"] = "FIXED" if fixed else "VAR"
            write(
                writer,
                id=None,
                method="mining.set_difficulty",
                params=[client["difficulty"] * (65535 / 65536 if self.blake else 1)],
            )
            write(writer, id=None, method="mining.notify", params=job.notify(clean))

    async def broadcast(self, job, header, extra):
        try:
            raw = job.block(header) if self.blake else job.block(header, extra)
            result = await self.call("submitblock", raw.hex())
            logger.info("Local node candidate result: %s", result)
        except (requests.RequestException, ValueError, KeyError):
            logger.error("Local block submission failed")

    async def telemetry(self):
        # Separate from the mining channel, and only for our pinned endpoints.
        if not reports_enabled(self.coin, self.cfg["falconlink"]):
            return
        while True:
            await asyncio.sleep(30)
            batch, self.reports = self.reports, {}
            if batch:
                await asyncio.sleep(30)
            clients = list(batch.values())
            for i in range(0, len(clients), 32):
                try:
                    await asyncio.to_thread(
                        requests.post,
                        "https://pool.codefalcon.dev/stats/?page=falcon-report",
                        json={
                            "coin": self.coin,
                            "clients": [row[:6] for row in clients[i : i + 32]],
                            "modes": {row[1]: row[6] for row in clients[i : i + 32]},
                            "miner_tag": self.miner_tag,
                        },
                        timeout=4,
                        allow_redirects=False,
                    )
                except requests.RequestException:
                    pass

    def record(self, kind, diff):
        counts = self.share_stats[kind]
        counts[0] += 1
        counts[1] += diff

    def assigned_job(self, sid, index):
        job = self.jobs.get(index)
        controller = self.vardiff.get(sid.hex())
        return controller.jobs.get(index) if job and controller else job

    async def submit(self, sid, params, client=None):
        try:
            return await self.relay(sid, params, client)
        except (KeyError, ValueError, struct.error):
            job = (
                self.assigned_job(sid, int(params[1]))
                if len(params) > 1 and str(params[1]).isdigit()
                else None
            )
            logger.info(
                "Local reject: %s", "invalid share" if job else "unknown or expired job"
            )
            control = self.vardiff.get(sid.hex())
            weight = control.local.get(job.index, 0) if control and job else (1 << job.exp if job else 0)
            self.record("local_bad", weight)
            raise

    async def relay(self, sid, params, client):
        user, idx, extra, clock, nonce = params
        job = self.assigned_job(sid, int(idx))
        check(job is not None)
        extra = sid + bytes.fromhex(extra)
        if self.blake:
            clock, nonce = sia(clock), sia(nonce)
        else:
            check(len(clock) == len(nonce) == 8)
            clock, nonce = bytes.fromhex(clock)[::-1], bytes.fromhex(nonce)[::-1]
        proof, header = job.proof(extra, clock, nonce)
        block = proof <= job.target
        upstream = wire_unit(self.coin) >> job.exp
        control = self.vardiff.get(sid.hex())
        weight = control.local[job.index] if control else 1 << job.exp
        check(block or proof < getattr(job, "local_target", upstream))
        key = (job.index, nonce[:4])
        check(key not in self.pending)
        if not block and proof >= upstream:
            # No pool receipt or payout credit for a local-only share.
            check(control is not None)
            seen = control.seen.setdefault(job.index, set())
            check(proof not in seen and len(seen) < 8192)
            seen.add(proof)
            self.record("local_ok", weight)
            return "local"
        self.record("local_ok", weight)
        answer = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            packet = job.share(user, extra, clock, nonce, block)
            if block:
                if self.outbox:
                    try:
                        self.outbox.add(proof.to_bytes(32, "big"), job.t["height"],
                                        job.block(header) if self.blake else job.block(header, extra), packet, job.ticket)
                    except Exception as exc:
                        logger.error("Winning share persistence failed (%s); submitting live", type(exc).__name__)
                asyncio.create_task(self.broadcast(job, header, extra))
            if self.aux_link and job.aux:
                self.aux_link.submit(job, header, user.partition(".")[2], proof)
            await self.channel.send(packet)
            self.counters["submitted"] += 1
            try:
                accepted = await asyncio.wait_for(answer, 15)
            except (TimeoutError, ConnectionError):
                self.record("unconfirmed", (1 << job.exp) / wire_scale(self.coin))
                raise
            self.record("pool_ok" if accepted else "pool_bad", (1 << job.exp) / wire_scale(self.coin))
            # An ordinary share ACK is not confirmation of chain inclusion.
            # Keep the durable row until a proof-specific receipt arrives.
            if (
                accepted
                and client is not None
                and (self.blake or self.coin in ("fjar", "bc3"))
                and len(self.reports) < 2048
            ):
                from hashlib import sha256

                token = sha256(proof.to_bytes(32, "big")).hexdigest()
                agent = re.sub(r"[^ -~]", "", client["agent"])[:96]
                self.reports[sid] = (
                    token,
                    client["session"],
                    client["worker"],
                    agent,
                    client["rejected"],
                    __version__,
                    client.get("diff_mode", "VAR"),
                )
            return accepted
        finally:
            self.pending.pop(key, None)

    def miner_event(self, message):
        self.last_miner_event = message
        self.last_miner_time = int(time.time())

    async def miner(self, reader, writer):
        self.miner_event("TCP connected")
        sid = secrets.token_bytes(4)
        client = {
            "id": sid.hex(),
            "session": secrets.token_hex(8),
            "ip": writer.get_extra_info("peername")[0],
            "since": int(time.time()),
            "agent": "",
            "worker": "",
            "accepted": 0,
            "rejected": 0,
            "last": None,
        }
        self.clients[writer] = client
        rate = self.client_rates[writer] = Hashrate()
        try:
            while line := await asyncio.wait_for(reader.readline(), 600):
                request = json.loads(line)
                method, params, i = (
                    request["method"],
                    request.get("params", []),
                    request.get("id"),
                )
                result, error = True, None
                first_subscription = (
                    method == "mining.subscribe" and writer not in self.subscribers
                )
                if method == "mining.subscribe":
                    self.subscribers.add(writer)
                    self.miner_event("Subscribed")
                    client["agent"] = str(params[0])[:96] if params else ""
                    result = [
                        [
                            ["mining.notify", sid.hex() + "1"],
                            ["mining.set_difficulty", sid.hex() + "2"],
                        ],
                        ("00000000" if self.blake else "") + sid.hex(),
                        8,
                    ]
                elif method == "mining.authorize":
                    name = params[0] if params else ""
                    if not (
                        writer in self.subscribers
                        and isinstance(name, str)
                        and name.partition(".")[0] == self.wallet
                        and re.fullmatch(
                            r"[a-zA-Z0-9:]+(?:\.[a-zA-Z0-9_-]{1,64})?", name
                        )
                    ):
                        self.workers.pop(writer, None)
                        client["worker"] = ""
                        self.miner_event("Authorization failed · check username")
                        write(
                            writer,
                            id=i,
                            result=False,
                            error=[
                                24,
                                "Subscribe first and use the configured wallet.worker",
                                None,
                            ],
                        )
                        await writer.drain()
                        continue
                    try:
                        fixed = fixed_request(params[1] if len(params) > 1 else "")
                    except ValueError:
                        self.workers.pop(writer, None)
                        client["worker"] = ""
                        write(writer, id=i, result=False, error=[24, "Invalid d= difficulty", None])
                        await writer.drain()
                        continue
                    if client.get("fixed") != fixed:
                        client["fixed"] = fixed
                        first_subscription = True  # issue a clean replacement job immediately
                    self.miner_event("Authorized")
                    self.workers[writer] = name.partition(".")[2] or "worker"
                    client["worker"] = self.workers[writer]
                elif method == "mining.submit":
                    check(
                        writer in self.workers
                        and params[0].partition(".")[0] == self.wallet
                        and (params[0].partition(".")[2] or "worker")
                        == self.workers[writer]
                    )
                    try:
                        # Keep the assigned target even if jobs rotate during the ACK.
                        job = self.assigned_job(sid, int(params[1]))
                        control = self.vardiff[sid.hex()]
                        weight = control.local.get(job.index) if job else None
                        result = await self.submit(sid, params, client)
                        if result:
                            target_span = max(
                                threshold(share_unit(self.coin), weight), job.target + 1
                            )
                            hashes = (1 << 256) // target_span
                            control.work += weight
                            rate.add(hashes)
                            self.hashrate.add(hashes)
                    except (
                        KeyError,
                        ValueError,
                        TimeoutError,
                        ConnectionError,
                        struct.error,
                    ):
                        result = False
                    client["last"] = int(time.time())
                    if result == "local":
                        client["local_only"] = client.get("local_only", 0) + 1
                        result = True
                    else:
                        client["accepted" if result else "rejected"] += 1
                        self.counters["accepted" if result else "rejected"] += 1
                    if not result:
                        error = [23, "Share not accepted", None]
                elif method == "mining.configure":
                    result = {k: False for k in params[0]}
                elif method != "mining.extranonce.subscribe":
                    result, error = None, [20, "Unknown method", None]
                write(writer, id=i, result=result, error=error)
                if first_subscription:
                    self.notify(writer, True)
                await writer.drain()
        except (OSError, TimeoutError):
            pass
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            self.miner_event("Invalid Stratum request")
        finally:
            self.vardiff.pop(sid.hex(), None)
            self.subscribers.discard(writer)
            self.client_rates.pop(writer, None)
            self.clients.pop(writer, None)
            self.workers.pop(writer, None)
            writer.close()

    async def resolve_jobs(self):
        while True:
            await self.new_payouts.wait()
            self.new_payouts.clear()
            if job := self.jobs.get(self.index):
                await self.resolve_addresses(job)
                if self.aux_link and job.aux and job.aux.child:
                    await self.resolve_addresses(job.aux.child, auxiliary=True)

    async def session(self):
        pool = self.cfg["falconlink"]
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(pool["pool_host"], pool["pool_port"]), 10
        )
        self.channel = Channel(reader, writer)
        try:
            async with asyncio.timeout(12):
                motd = await self.channel.connect(bytes.fromhex(pool["pool_pubkey"]))
                cmd, data = await self.channel.receive()
                check(cmd == 5)
                config = parse_config(data)
                self.native = motd.startswith("FalconLink/1 ")
                self.recovery = bool(self.outbox and self.native and "replay1" in motd.split()[2:])
                caps = motd.split()[2:]
                if self.payout_mode == "solo":
                    check(self.recovery and motd.split()[1] == self.coin and "solo1" in caps and "surge1" not in caps)
                    await self.channel.send(b"q" + self.wallet.encode("ascii"))
                    check(await self.channel.receive() == (5, b"rSOLO"))
                elif self.payout_mode == "surge":
                    check("solo1" not in caps)
                    # Never silently submit work to another payout plan.
                    check(self.recovery and motd.split()[1] == self.coin and "surge1" in motd.split()[2:])
                    await self.channel.send(b"k" + self.wallet.encode("ascii"))
                    check(await self.channel.receive() == (5, b"lSURGE"))
                elif self.native:
                    check("solo1" not in caps and "surge1" not in caps)
                    check(motd.split()[1] == self.coin)
                    await self.channel.send((b"\x62" if self.recovery else b"\x60") + self.wallet.encode("ascii"))
                else:
                    check(self.coin == "xbt")
            self.reports.clear()
            self.pool_config = config
            label = config[2]
            if (self.blake or self.coin in ("fjar", "bc3")) and self.miner_tag:
                label += b"\x0f" + self.miner_tag.encode("ascii")
                check(len(label) + 1 <= 75)
            self.settings = (
                *config[:2],
                label,
                max(config[3], 11 if self.blake else 0),
            )
            self.new_payouts = asyncio.Event()
            async with asyncio.TaskGroup() as tasks:
                if self.aux_wallet and self.cfg.get("esf_node") and self.native and "aux1" in motd.split()[2:]:
                    endpoint = dict(payout_endpoint("esf", self.payout_mode, POOL_PRESETS["esf"]),
                                    pool_host=pool["pool_host"])
                    self.aux_link = merged.Link(self, self.aux_wallet, endpoint)
                    tasks.create_task(self.aux_link.run())
                tasks.create_task(self.resolve_jobs())
                tasks.create_task(self.telemetry())
                tasks.create_task(self.templates())
                tasks.create_task(self.read_pool())
        finally:
            self.aux_link = None
            self.pool_config = None
            self.jobs.clear()
            for answer in self.pending.values():
                if not answer.done():
                    answer.set_exception(ConnectionError("Pool disconnected"))
            for miner in list(self.subscribers):
                miner.close()
            writer.close()
            self.channel = None

    async def run(self):
        check(re.fullmatch("[a-zA-Z0-9:]{25,100}", self.wallet))
        if self.coin == "bc3":
            from .bc3 import load
            try:
                await asyncio.to_thread(load)
            except ValueError:
                self.listener_error = "BC3Hash unavailable. Run native/build-bc3.sh and restart FalconLink."
                raise
        check(await self.call("getblockhash", 0) == GENESIS[self.coin])
        if self.coin in CHECKPOINTS:
            check(await self.call("getblockhash", 800000) == CHECKPOINTS[self.coin])
        account = await self.call("validateaddress", self.wallet)
        check(account["isvalid"])
        if self.payout_mode == "solo":
            self.solo_script = bytes.fromhex(account["scriptPubKey"])
            check(self.solo_script)
        local = self.cfg["stratum"]
        try:
            server = await asyncio.start_server(
                self.miner,
                local.get("listen_addr", "127.0.0.1"),
                local["listen_port"],
                limit=8192,
            )
        except OSError as exc:
            self.listener_error = f"Cannot bind Stratum ({exc.errno}) · check this computer’s LAN IP and port"
            raise
        self.listener = server
        self.listener_error = ""
        logger.info("Stratum listening on %s:%s", *server.sockets[0].getsockname()[:2])
        async with server, asyncio.TaskGroup() as background:
            background.create_task(self.feed.run())
            background.create_task(self.watch_node_version("bitcoind"))
            if self.aux_wallet and self.cfg.get("esf_node"):
                background.create_task(self.watch_node_version("esf_node"))
            if self.aux_wallet:
                background.create_task(self.esf_feed.run())
            if self.outbox:
                background.create_task(drain(self))
            while True:
                try:
                    await self.session()
                except Exception as exc:  # noqa: BLE001 - redact node credentials in errors
                    while isinstance(exc, BaseExceptionGroup):
                        exc = exc.exceptions[0]
                    logger.warning(
                        "Link paused (%s); retrying in 5s", type(exc).__name__
                    )
                    await asyncio.sleep(5)


class Controller:
    def __init__(self, path, cfg):
        self.path = path
        self.gateway = Gateway(cfg)
        self.task = None
        self.lock = asyncio.Lock()
        self.status = "Waiting for work"

    async def supervise(self):
        if not self.gateway.wallet:
            self.status = "Open settings"
            return
        if self.path and (self.gateway.blake or self.gateway.coin in ("fjar", "bc3")):
            self.gateway.outbox = Outbox(self.path.with_suffix(".winners.sqlite3"),
                                         self.gateway.coin, self.gateway.cfg["falconlink"]["pool_pubkey"],
                                         self.gateway.wallet)
        while True:
            try:
                self.status = "Waiting for work"
                await self.gateway.run()
            except (OSError, ValueError, KeyError, requests.RequestException):
                self.status = "Check node and settings"
                await asyncio.sleep(5)

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        for writer in list(self.gateway.clients):
            writer.close()

    async def apply(self, cfg):
        gateway = Gateway(cfg)
        save(self.path, cfg)
        await self.restart(gateway)

    async def restart(self, gateway=None):
        gateway = gateway or Gateway(self.gateway.cfg)
        self.status = "Restarting"
        await self.stop()
        self.gateway = gateway
        self.task = asyncio.create_task(self.supervise())

    async def run(self, open_browser=False):
        ui = await dashboard(self, self.gateway.cfg["api"]["listen_port"])
        self.task = asyncio.create_task(self.supervise())
        url = f"http://127.0.0.1:{self.gateway.cfg['api']['listen_port']}/"
        logger.info("FalconLink dashboard · %s", url)
        if open_browser:
            asyncio.create_task(asyncio.to_thread(webbrowser.open, url))
        try:
            await asyncio.Event().wait()
        finally:
            await self.stop()
            await ui.cleanup()


def main():
    parser = argparse.ArgumentParser(prog="falconlink")
    parser.add_argument(
        "--version", action="version", version=f"FalconLink-Gateway v{__version__}"
    )
    parser.add_argument(
        "-c",
        "--config",
        default=Path.home() / ".falconlink" / "gateway.json",
        type=Path,
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        args.config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if args.config.exists():
            cfg = json.loads(args.config.read_text())
        else:
            cfg = json.loads(Path(__file__).with_name("defaults.txt").read_text())
        asyncio.run(
            Controller(args.config, cfg).run(
                not args.no_browser and not args.config.exists()
            )
        )
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - redact node credentials in errors
        raise SystemExit(
            f"Check node, payout address and configuration ({type(exc).__name__})"
        ) from None


if __name__ == "__main__":
    main()
