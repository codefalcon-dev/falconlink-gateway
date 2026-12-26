"""Independent, optional ESF channel. No node credentials or primary wallet sent."""
import asyncio
import logging
import time
from dataclasses import dataclass

from .wire import Channel, check
from .work import Cursor, counted, parse_config

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Auxiliary:
    height: int
    target: int
    commitments: dict
    received: float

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

    def current(self):
        if self.work and time.monotonic() - self.work.received < 35:
            return self.work

    def submit(self, job, header, worker):
        if self.queue is None or not job.aux:
            return
        packet = bytes([103, job.exp]) + header + worker.encode("ascii")[:64]
        try:
            self.queue.put_nowait(packet)
        except asyncio.QueueFull:
            self.rejected += 1
            log.warning("ESF queue full; primary share unaffected")

    async def send(self, channel):
        while True:
            await channel.send(await self.queue.get())

    async def receive(self, channel):
        while True:
            cmd, data = await asyncio.wait_for(channel.receive(), 30)
            if cmd == 1:
                continue
            check(cmd == 5)
            if data == b"\x68\x01":
                self.accepted += 1
            elif data == b"\x68\x00":
                self.rejected += 1
            else:
                self.work = Auxiliary.parse(data)
                self.gateway.refresh.set()

    async def run(self):
        while True:
            writer = None
            try:
                async with asyncio.timeout(10):
                    reader, writer = await asyncio.open_connection(
                        self.endpoint["pool_host"], self.endpoint["pool_port"])
                    channel = Channel(reader, writer)
                    hello = await channel.connect(bytes.fromhex(self.endpoint["pool_pubkey"]))
                    check(hello.startswith("FalconLink/1 esf ") and "aux1" in hello.split()[2:])
                    cmd, config = await channel.receive()
                    check(cmd == 5 and parse_config(config)[3] <= self.gateway.settings[3])
                    await channel.send(b"\x65" + counted(self.gateway.coin.encode("ascii"))
                                       + counted(self.wallet.encode("ascii"))
                                       + self.gateway.miner_tag.encode("ascii"))
                self.queue = asyncio.Queue(256)
                async with asyncio.TaskGroup() as group:
                    group.create_task(self.send(channel))
                    group.create_task(self.receive(channel))
            except Exception as exc:
                log.warning("ESF unavailable (%s); continuing primary mining", type(exc).__name__)
            finally:
                if writer:
                    writer.close()
                if self.work:
                    self.gateway.refresh.set()
                self.queue = self.work = None
            await asyncio.sleep(10)
