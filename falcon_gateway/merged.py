# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Independent, optional ESF channel. No node credentials or primary wallet sent."""
import asyncio
import logging
import time
from dataclasses import dataclass

from . import local_esf
from .outbox import Outbox
from .work import GENESIS, rules
from .wire import Channel, check
from .work import Cursor, counted, parse_config

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Auxiliary:
    height: int
    target: int
    commitments: dict
    received: float
    child: object = None

    @classmethod
    def parse(cls, packet):
        r = Cursor(packet)
        check(r.number() == 102)
        height, target, floor = r.number(4), int.from_bytes(r.take(32), "big"), r.number()
        check(height and target and 0 <= floor <= 52)
        commitments = {e: r.take(32) for e in range(floor, 53)}
        check(not r.data and all(any(x) for x in commitments.values()))
        return cls(height, target, commitments, time.monotonic())


class Link:
    def __init__(self, gateway, wallet, endpoint):
        self.gateway, self.wallet, self.endpoint = gateway, wallet, endpoint
        self.work = self.queue = None
        self.accepted = self.rejected = 0
        self.outbox = None
        if gateway.outbox:
            scope = "esf-aux:" + gateway.coin + ":" + gateway.payout_mode
            self.outbox = Outbox(gateway.outbox.path, scope, endpoint["pool_pubkey"], wallet)
        self.status = "Connecting to ESF pool"

    def current(self):
        if self.work and time.monotonic() - self.work.received < 35:
            return self.work

    async def rpc(self, method, *params):
        return await asyncio.to_thread(self.gateway.rpc, method, *params, section="esf_node")

    async def broadcast(self, block):
        try:
            result = await self.rpc("submitblock", block.hex())
            if result not in (None, "duplicate"):
                log.warning("Local ESF node declined candidate: %s", result)
        except Exception as exc:
            log.warning("Local ESF broadcast failed (%s); pool submits independently", type(exc).__name__)

    def submit(self, job, header, worker, proof=None):
        packet = bytes([103, job.exp]) + header + worker.encode("ascii")[:64]
        if job.aux and job.aux.child and proof is not None and proof <= job.aux.child.target:
            _, child_header, child = local_esf.variant(job.aux.child, job.exp)
            raw = child.block(child_header + header)
            if self.outbox:
                try:
                    self.outbox.add(proof.to_bytes(32, "big"), job.aux.height,
                                    raw, packet, child.ticket)
                except Exception as exc:
                    log.error("ESF winner persistence failed (%s); submitting live", type(exc).__name__)
            asyncio.create_task(self.broadcast(raw))
        if self.queue is None or not job.aux:
            return
        try:
            self.queue.put_nowait(packet)
        except asyncio.QueueFull:
            self.rejected += 1
            log.warning("ESF queue full; primary share unaffected")

    async def retry_winners(self):
        # Use the normal single writer. A replay never counts as another live share.
        while True:
            try:
                row = await asyncio.to_thread(self.outbox.next)
                if row:
                    proof, height, raw, packet, ticket = row
                    await self.queue.put(b"\x6f" + ticket + packet[1:])
                    tip = await self.rpc("getblockcount")
                    if tip == height - 1:
                        await self.broadcast(raw)
                    elif tip - height >= 4320:
                        block_hash = await self.rpc("getblockhash", height)
                        block = await self.rpc("getblock", block_hash, 0)
                        if bytes.fromhex(block)[164:328] != raw[164:328]:
                            log.warning("Retiring non-canonical ESF winner at %d", height)
                            await asyncio.to_thread(self.outbox.ack, proof)
            except Exception as exc:
                log.warning("ESF winner retained for retry (%s)", type(exc).__name__)
            await asyncio.sleep(3)

    async def send(self, channel):
        while True:
            await channel.send(await self.queue.get())

    async def templates(self, config):
        self.status = "Check ESF RPC and network"
        check(await self.rpc("getblockhash", 0) == GENESIS["esf"])
        fee, pool, label, floor = config
        if self.gateway.miner_tag:
            label += b"\x0f" + self.gateway.miner_tag.encode("ascii")
        while True:
            self.status = "Waiting for synced ESF node"
            t = await self.rpc("getblocktemplate", {"rules": rules("esf")})
            self.status = "Waiting for pool allocation"
            self.queue.put_nowait(local_esf.offer(t))
            reply = await asyncio.wait_for(self.assignments.get(), 12)
            if reply == b"\x6c":
                self.status = "ESF chain tips differ"
                self.work = None
                self.gateway.refresh.set()
                await asyncio.sleep(2)
                continue
            ticket, expected, outputs = local_esf.read_assignment(reply, t["coinbasevalue"])
            if self.gateway.payout_mode == "solo":
                value = t["coinbasevalue"]
                check(len(outputs) == 1 and outputs[0][0] == value - value // 100)
                check(local_esf.payout_address(outputs[0][1].hex()) == self.wallet)
            base = local_esf.child(t, (fee, pool, label, floor), outputs, ticket)
            self.status = "Validating ESF template"
            check(local_esf.variant(base, floor)[0] == expected)
            check(await self.rpc("getblocktemplate", local_esf.proposal(base)) is None)
            commitments = {e: local_esf.variant(base, e)[0] for e in range(floor, 53)}
            self.work = Auxiliary(t["height"], int(t["target"], 16), commitments, time.monotonic(), base)
            self.gateway.refresh.set()
            self.status = "Waiting for primary job"
            for _ in range(7):
                await self.gateway.esf_feed.wait(2)
                if await self.rpc("getbestblockhash") != t["previousblockhash"]:
                    break

    async def receive(self, channel):
        while True:
            cmd, data = await asyncio.wait_for(channel.receive(), 30)
            if cmd == 1:
                continue
            check(cmd == 5)
            if data[:1] == b"\x70" and self.outbox:
                check(len(data) == 33)
                await asyncio.to_thread(self.outbox.ack, data[1:])
            elif data == b"\x68\x01":
                self.accepted += 1
            elif data == b"\x68\x00":
                self.rejected += 1
            else:
                check(data[:1] == b"\x6b" or data == b"\x6c")
                self.assignments.put_nowait(data)

    async def run(self):
        while True:
            writer = None
            try:
                self.status = "Connecting to ESF pool"
                async with asyncio.timeout(10):
                    reader, writer = await asyncio.open_connection(
                        self.endpoint["pool_host"], self.endpoint["pool_port"])
                    channel = Channel(reader, writer)
                    hello = await channel.connect(bytes.fromhex(self.endpoint["pool_pubkey"]))
                    check(hello.startswith("FalconLink/1 esf ") and "aux2" in hello.split()[2:])
                    surge = self.gateway.payout_mode == "surge"
                    solo = self.gateway.payout_mode == "solo"
                    caps = hello.split()[2:]
                    check(("solo1" in caps) == solo)
                    check(not solo or ("auxsolo1" in caps and "auxreplay1" in caps))
                    check(("surge1" in caps) == surge)
                    check(not surge or "auxsurge1" in caps)
                    cmd, config = await channel.receive()
                    check(cmd == 5 and parse_config(config)[3] <= self.gateway.settings[3])
                    await channel.send((b"s" if solo else b"m" if surge else b"\x69") + counted(self.gateway.coin.encode("ascii"))
                                       + counted(self.wallet.encode("ascii"))
                                       + self.gateway.miner_tag.encode("ascii"))
                    if solo:
                        check(await channel.receive() == (5, b"tAUX-SOLO"))
                    elif surge:
                        check(await channel.receive() == (5, b"nAUX-SURGE"))
                self.assignments = asyncio.Queue(1)
                self.queue = asyncio.Queue(256)
                async with asyncio.TaskGroup() as group:
                    group.create_task(self.templates(parse_config(config)))
                    if self.outbox and "auxreplay1" in caps:
                        group.create_task(self.retry_winners())
                    group.create_task(self.send(channel))
                    group.create_task(self.receive(channel))
            except Exception as exc:
                log.warning("ESF unavailable: %s (%s); continuing primary mining", self.status, type(exc).__name__)
            finally:
                if writer:
                    writer.close()
                if self.work:
                    self.gateway.refresh.set()
                self.queue = self.work = None
            await asyncio.sleep(10)
