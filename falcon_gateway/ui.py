# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Local-only control plane. Never send stored RPC credentials to the browser."""

import asyncio
import base64
import copy
import hashlib
import hmac
import ipaddress
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web

from . import __version__
from .miner_info import discovery
from .wire import check
from .difficulty import settings as difficulty_settings
from .work import PROFILES, share_unit, wire_scale

ROOT = Path(__file__).with_name("static")


def merged_display(job, aux):
    """Only show payouts committed to the current job, not a pending replacement."""
    if not job or not job.aux:
        return None, "primary" if job else "waiting"
    if not aux:
        return None, "waiting"
    if job.aux.height == aux.height and job.aux.commitments == aux.commitments and aux.child:
        return aux.child, "active"
    if time.monotonic() - aux.received < 5:
        return None, "refreshing"
    return None, "waiting"
ASSETS = {
    "index.html",
    "codefalcon.png",
    "xbt.png",
    "xbtc.png",
    "fjar.png",
    "bc3.png",
    "esf.png",
    "falcon-night.webp",
    "chakra-bold.ttf",
    "ui.js",
    "style.css",
}


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def authorized(cfg, encoded):
    lock = cfg.get("settings_lock")
    if not lock:
        return True
    if not encoded or len(encoded) > 2048:
        return False
    try:
        password = base64.b64decode(encoded, validate=True).decode()
        return hmac.compare_digest(
            password_hash(password, bytes.fromhex(lock["salt"])), lock["hash"]
        )
    except ValueError:
        return False


POOL_PRESETS = {
    "bc3": {
        "pool_host": "falconlink.codefalcon.dev",
        "pool_port": 28919,
        "pool_pubkey": "1af7aad88d52c89c8b7d3d7ea89cca3be05cf43beec9a7697b711d13b078b635f7f3131a3f4fe35d19849c959a7e646d12ff6f5d186410d3f3790bdadaab8c17",
    },
    "fjar": {
        "pool_host": "falconlink.codefalcon.dev",
        "pool_port": 28916,
        "pool_pubkey": "c8ab0831afcbea16a501237adf841b74783ad6f746caab257170728c5ff9ef56a3d97c8159f9f3f7a99159fefa649c85b4fcd0dcfd941d99672d23299d26f543",
    },
    "xbt": {
        "pool_host": "falconlink.codefalcon.dev",
        "pool_port": 28915,
        "pool_pubkey": "4c511f76e0a8e0de8b2e2b5dd2390afad6ed22d5f601fe85643b22fd13b0264b1c695a688e284ee0cf3577b7e9a87cac7faca2fadc859dc6dc7917e36a9d133e",
    },
    "xbtc": {
        "pool_host": "falconlink.codefalcon.dev",
        "pool_port": 28917,
        "pool_pubkey": "f2b405ebde226a7a67284812427dbb88c50efc0a564580452195ee2af5ded4a1fa16733b82422d56b82d451a68b0e521b091178fd2b489f7bbd9908f93645f0d",
    },
    "esf": {
        "pool_host": "falconlink.codefalcon.dev",
        "pool_port": 28918,
        "pool_pubkey": "d7e45de725987dc6092cc3b7bfb15d8bbfb2feb2f26bf88223079f37845d86e3012b59fe79776fe659a08c10bd0bc751e9b744e84e5123941402461a77035218",
    },
}


SURGE_PORTS = {"xbt": 28925, "fjar": 28926, "xbtc": 28927, "esf": 28928, "bc3": 28929}


SOLO_PORTS = {coin: port + 10 for coin, port in SURGE_PORTS.items()}


def payout_endpoint(coin, mode, link):
    check(mode in ("tides", "surge", "solo"))
    # Upgrade known presets only, leaving private servers and custom keys intact.
    preset = POOL_PRESETS.get(coin)
    if preset and link.get("pool_pubkey") == preset["pool_pubkey"] and link.get("pool_port") in (
        preset["pool_port"], SURGE_PORTS[coin], SOLO_PORTS[coin]
    ):
        return dict(link, pool_port={"tides": preset["pool_port"], "surge": SURGE_PORTS[coin], "solo": SOLO_PORTS[coin]}[mode])
    return link


LEGACY_XBT_MERGED = dict(POOL_PRESETS["xbt"], pool_port=28919,
                  pool_pubkey="d43ea5df347287d2771136abcb714207f465904654f2f27b73d165fd24bd08bdca7b279837208efb685721764d8fa26437522adfe91b558a97b1d6ac252d920e")

def public_rpc_url(value):
    if not value:
        return ""
    url = urlsplit(value)
    host = url.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{url.scheme}://{host}" + (f":{url.port}" if url.port else "")


def safe_config(cfg):
    node = cfg["bitcoind"]
    return dict(
        coin=cfg["mining"].get("coin", "xbt"),
        payout_mode=cfg["mining"].get("payout_mode", "tides"),
        wallet=cfg["mining"]["pool_address"],
        esf_rpcurl=public_rpc_url(cfg.get("esf_node", {}).get("rpcurl", "")),
        esf_rpcuser=cfg.get("esf_node", {}).get("rpcuser", ""),
        esf_address=cfg["mining"].get("esf_address", ""),
        miner_tag=cfg["mining"].get("miner_tag", "FalconLink"),
        zmq_port=node.get("zmq_port", ""),
        esf_zmq_port=cfg.get("esf_node", {}).get("zmq_port", ""),
        rpcurl=public_rpc_url(node["rpcurl"]),
        rpcuser=node["rpcuser"],
        listen_addr=cfg["stratum"].get("listen_addr", "127.0.0.1"),
        listen_port=cfg["stratum"]["listen_port"],
        profiles=PROFILES,
        presets=POOL_PRESETS,
        surge_ports=SURGE_PORTS,
        solo_ports=SOLO_PORTS,
        locked=bool(cfg.get("settings_lock")),
        difficulty=difficulty_settings(cfg["mining"].get("coin", "xbt"), cfg["stratum"])[0],
        minimum_difficulty=difficulty_settings(cfg["mining"].get("coin", "xbt"), cfg["stratum"])[1],
        **{k: cfg["falconlink"][k] for k in ("pool_host", "pool_port", "pool_pubkey")},
    )


def node_settings(old, fields):
    node = dict(old)
    url = urlsplit(fields["rpcurl"])
    check(
        url.scheme in ("http", "https")
        and url.hostname
        and url.port
        and url.username is None
        and not url.query
        and not url.fragment
        and url.path in ("", "/")
    )
    if not fields.get("rpcpassword"):
        check(
            node.get("rpcurl", "").rstrip("/") == fields["rpcurl"].rstrip("/")
            and node["rpcuser"] == fields["rpcuser"]
            and node["rpcpassword"]
        )
    else:
        node["rpcpassword"] = fields["rpcpassword"]
    port = str(fields.get("zmq_port", old.get("zmq_port", ""))).strip()
    if port:
        check(re.fullmatch("[0-9]{1,5}", port) and 1 <= int(port) <= 65535)
        node["zmq_port"] = int(port)
    else:
        node.pop("zmq_port", None)
    node.update(rpcurl=fields["rpcurl"], rpcuser=fields["rpcuser"])
    return node


def updated(old, fields):
    cfg = copy.deepcopy(old)
    coin = fields["coin"]
    check(coin in PROFILES and re.fullmatch("[A-Za-z0-9:]{25,100}", fields["wallet"]))
    cfg["bitcoind"] = node_settings(cfg["bitcoind"], fields)
    ip = ipaddress.ip_address(fields["listen_addr"])
    check(
        ip.version == 4
        and ip.is_private
        and not ip.is_unspecified
        and not ip.is_multicast
    )
    check(re.fullmatch("[a-zA-Z0-9.-]{1,253}", fields["pool_host"]))
    check(re.fullmatch("[a-fA-F0-9]{128}", fields["pool_pubkey"]))
    check(
        1 <= int(fields["pool_port"]) <= 65535
        and 1024 <= int(fields["listen_port"]) <= 65535
    )
    check(int(fields["listen_port"]) != cfg["api"]["listen_port"])
    cfg["falconlink"] = {
        "pool_host": fields["pool_host"],
        "pool_port": int(fields["pool_port"]),
        "pool_pubkey": fields["pool_pubkey"],
    }
    cfg["stratum"] = {"listen_addr": str(ip), "listen_port": int(fields["listen_port"])}
    initial, minimum = difficulty_settings(coin, fields)
    cfg["stratum"].update(difficulty=initial, minimum_difficulty=minimum)
    password = fields.get("new_password", "")
    if password:
        check(
            isinstance(password, str)
            and len(password) <= 256
            and not fields.get("remove_password")
        )
        salt = os.urandom(16)
        cfg["settings_lock"] = {
            "salt": salt.hex(),
            "hash": password_hash(password, salt),
        }
    elif fields.get("remove_password"):
        cfg.pop("settings_lock", None)
    miner_tag = fields.get("miner_tag", "FalconLink").strip()
    check(re.fullmatch(r"[ -~]{0,32}", miner_tag))
    mode = fields.get("payout_mode", cfg.get("mining", {}).get("payout_mode", "tides"))
    check(mode in ("tides", "surge", "solo"))
    cfg["falconlink"] = payout_endpoint(coin, mode, cfg["falconlink"])
    cfg["mining"] = {
        "payout_mode": mode,
        "coin": coin,
        "pool_address": fields["wallet"],
        "miner_tag": miner_tag,
    }
    aux = fields.get("esf_address", "").strip()
    if aux:
        from .gateway import merged_enabled
        check(merged_enabled(coin, cfg["falconlink"]))
        check(re.fullmatch(r"(?:esf1[a-z0-9]{22,86}|[MN][a-zA-Z0-9]{25,34})", aux))
        cfg["mining"]["esf_address"] = aux
        check(fields.get("esf_rpcuser", "").strip())
        cfg["esf_node"] = node_settings(old.get("esf_node", {}), {
            key: fields.get("esf_" + key, "")
            for key in ("rpcurl", "rpcuser", "rpcpassword", "zmq_port")
        })
        check(cfg["esf_node"]["rpcurl"].rstrip("/") != cfg["bitcoind"]["rpcurl"].rstrip("/"))
    else:
        cfg.pop("esf_node", None)
    return cfg


def save(path, cfg):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            json.dump(cfg, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


STARTED = time.monotonic()


def job_info(j, coin):
    if not j:
        return None
    t = j.t
    tx = t["transactions"]

    def total(field):
        return sum(x[field] for x in tx) if all(field in x for x in tx) else None

    return {
        "created": j.created,
        "previous": t["previousblockhash"],
        "target": t["target"],
        "witness": t.get("default_witness_commitment"),
        "difficulty": share_unit(coin) / (j.target + 1),
        "version": j.version,
        "bits": t["bits"],
        "time": t["curtime"],
        "minimum": t.get("mintime"),
        "limits": [t.get(k) for k in ("sizelimit", "weightlimit", "sigoplimit")],
        "size": sum(map(len, j.txs)),
        "weight": total("weight"),
        "sigops": total("sigops"),
        "transactions": len(tx),
    }


def public_address(value):
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if not address.is_global or address.is_multicast or "%" in value:
        return None
    return str(address)


async def lookup_public_ip():
    async with ClientSession(timeout=ClientTimeout(total=4)) as session:
        for url in ("https://api.ipify.org", "https://api6.ipify.org"):
            try:
                async with session.get(url, allow_redirects=False) as response:
                    if response.status == 200:
                        address = public_address((await response.content.readline()).decode("ascii"))
                        if address:
                            return address
            except (ClientError, OSError, ValueError, asyncio.TimeoutError):
                continue
    return None


async def dashboard(controller, port):
    @web.middleware
    async def local(request, handler):
        if request.host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise web.HTTPForbidden()
        if request.method == "POST" and (
            request.headers.get("Origin") != "http://" + request.host
            or request.content_type != "application/json"
            or request.headers.get("X-FalconLink") != "settings"
        ):
            raise web.HTTPForbidden()
        result = await handler(request)
        result.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; style-src 'self' 'unsafe-inline'",
            }
        )
        return result

    app = web.Application(middlewares=[local], client_max_size=8192)

    # Only a dashboard visit initiates an outbound lookup, not monitoring polls.
    public_ip = None
    expires = 0.0
    lookup = None

    async def refresh_ip():
        nonlocal public_ip, expires
        public_ip = await lookup_public_ip()
        expires = time.monotonic() + (600 if public_ip else 60)

    async def cleanup_ip(app):
        if lookup is not None:
            lookup.cancel()
            await asyncio.gather(lookup, return_exceptions=True)

    app.on_cleanup.append(cleanup_ip)

    async def stats(request):
        g = controller.gateway
        j = g.jobs.get(g.index)
        aux = g.aux_link.current() if g.aux_link else None
        child, aux_state = merged_display(j, aux) if g.aux_wallet else (None, "off")
        return web.json_response(
            dict(
                version=__version__,
                public_ip=public_ip,
                checking_ip=lookup is not None and not lookup.done(),
                node_version=g.node_versions.get("bitcoind"),
                aux_node_version=g.node_versions.get("esf_node"),
                miner_info=discovery(g),
                merged=bool(g.aux_wallet),
                zmq=g.feed.stats(),
                esf_zmq=g.esf_feed.stats(),
                aux_local=bool(g.cfg.get("esf_node")),
                aux_state=aux_state,
                aux_status=g.aux_link.status if g.aux_link else None,
                aux_height=aux.height if child else None,
                aux_reward=child.t["coinbasevalue"] if child else None,
                aux_payouts=[
                    dict(p, address=g.esf_addresses.get(p["script"]),
                         mine=bool(g.aux_wallet and g.esf_addresses.get(p["script"]) == g.aux_wallet))
                    for p in child.payouts
                ] if child else [],
                aux_accepted=g.aux_link.accepted if g.aux_link else 0,
                aux_rejected=g.aux_link.rejected if g.aux_link else 0,
                locked=bool(g.cfg.get("settings_lock")),
                miner_tag=g.miner_tag if j and (g.blake or g.coin in ("fjar","bc3")) else None,
                uptime=int(time.monotonic() - STARTED),
                share_stats=g.share_stats,
                public_key=g.cfg["falconlink"]["pool_pubkey"],
                current_job=job_info(j, g.coin),
                connected=g.pool_config is not None,
                tag=g.pool_config[2].decode("utf-8", "replace").strip("\0")
                if g.pool_config
                else None,
                minimum=(1 << g.pool_config[3]) / wire_scale(g.coin) if g.pool_config else None,
                requested=g.difficulty,
                minimum_difficulty=g.minimum_difficulty,
                payout_mode=g.payout_mode,
                upstream=g.cfg["falconlink"]["pool_host"]
                + ":"
                + str(g.cfg["falconlink"]["pool_port"]),
                miner_host=g.cfg["stratum"].get("listen_addr", "127.0.0.1"),
                miner_port=g.cfg["stratum"]["listen_port"],
                listening=bool(g.listener and g.listener.is_serving()),
                listener_error=g.listener_error,
                miner_event=g.last_miner_event,
                miner_time=g.last_miner_time,
                wallet=g.wallet,
                online=bool(j),
                chain=g.coin.upper() + " · " + PROFILES[g.coin],
                coin=g.coin.upper(),
                status=controller.status,
                height=j.t["height"] if j else None,
                workers=list(g.workers.values()),
                hashrate=g.hashrate.rate(),
                clients=[
                    dict(client, hashrate=g.client_rates[writer].rate())
                    for writer, client in g.clients.items()
                ],
                difficulty=(1 << j.exp) / wire_scale(g.coin) if j else None,
                payouts=[
                    dict(p, address=g.addresses.get(p["script"])) for p in j.payouts
                ]
                if j
                else [],
                reward=j.t["coinbasevalue"] if j else None,
                job_id=j.index if j else None,
                **g.counters,
            )
        )

    async def settings(request):
        try:
            async with controller.lock:
                current = controller.gateway.cfg
                if not await asyncio.to_thread(
                    authorized, current, request.headers.get("X-Settings-Key")
                ):
                    return web.json_response(
                        {"error": "Settings password required."}, status=401
                    )
                if request.method == "GET":
                    return web.json_response(safe_config(current))
                if request.path == "/restart":
                    if (await request.json()).get("confirm") is not True:
                        return web.json_response({"ok": False}, status=400)
                    await controller.restart()
                    return web.json_response({"ok": True})
                fields = await request.json()
                cfg = await asyncio.to_thread(updated, current, fields)
                await controller.apply(cfg)
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            return web.json_response(
                {
                    "error": "Check the wallet, ports, key and LAN IP. Re-enter the password when changing RPC details."
                },
                status=400,
            )
        return web.json_response({"ok": True})

    async def asset(request):
        nonlocal lookup, public_ip
        name = request.path[1:] or "index.html"
        if name not in ASSETS:
            raise web.HTTPNotFound()
        if name == "index.html" and time.monotonic() >= expires and (lookup is None or lookup.done()):
            public_ip = None
            lookup = asyncio.create_task(refresh_ip())
        return web.FileResponse(ROOT / name)

    async def miner_info(request):
        return web.json_response(discovery(controller.gateway))

    app.router.add_get("/miner.json", miner_info)
    app.router.add_get("/stats.json", stats)
    app.router.add_get("/settings", settings, allow_head=False)
    app.router.add_post("/settings", settings)
    app.router.add_post("/restart", settings)
    app.router.add_get("/{name:.*}", asset)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner
