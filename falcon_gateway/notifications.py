# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""ZMQ is a wake-up hint only. RPC remains authoritative for both chains."""
import asyncio
import logging
import time
from urllib.parse import urlsplit

import zmq
import zmq.asyncio
from zmq.utils.monitor import parse_monitor_message


class BlockFeed:
    def __init__(self, node):
        self.port = node.get("zmq_port")
        self.host = urlsplit(node["rpcurl"]).hostname if self.port else None
        self.connected = False
        self.last = None
        self.wake = asyncio.Event()

    def stats(self):
        return dict(port=self.port, connected=self.connected, last=self.last)

    async def wait(self, seconds):
        try:
            await asyncio.wait_for(self.wake.wait(), seconds)
        except TimeoutError:
            pass
        self.wake.clear()

    async def run(self):
        if not self.port:
            return
        while True:
            try:
                await self.listen()
            except Exception as exc:
                logging.warning("ZMQ unavailable (%s); using RPC", type(exc).__name__)
            finally:
                self.connected = False
            await asyncio.sleep(5)

    async def listen(self):
        ctx = zmq.asyncio.Context.instance()
        with ctx.socket(zmq.SUB) as sub:
            sub.linger = 0
            sub.rcvhwm = 16
            sub.maxmsgsize = 1024
            sub.reconnect_ivl = 1000
            sub.heartbeat_ivl = 10000
            sub.heartbeat_timeout = 30000
            sub.subscribe(b"hashblock")
            host = self.host
            if ":" in host:
                sub.ipv6 = 1
                host = f"[{host}]"
            events = zmq.EVENT_HANDSHAKE_SUCCEEDED | zmq.EVENT_DISCONNECTED
            with sub.get_monitor_socket(events=events) as monitor:
                monitor.linger = 0
                sub.connect(f"tcp://{host}:{self.port}")
                poll = zmq.asyncio.Poller()
                poll.register(monitor, zmq.POLLIN)
                poll.register(sub, zmq.POLLIN)
                while True:
                    ready = dict(await poll.poll())
                    if monitor in ready:
                        msg = parse_monitor_message(await monitor.recv_multipart())
                        self.connected = msg["event"] == zmq.EVENT_HANDSHAKE_SUCCEEDED
                    if sub in ready:
                        parts = await sub.recv_multipart()
                        if (len(parts) in (2, 3) and parts[0] == b"hashblock"
                                and len(parts[1]) == 32):
                            self.last = int(time.time())
                            self.wake.set()
                            # Coalesce bursts during reorgs and bound RPC load.
                            await asyncio.sleep(0.2)
