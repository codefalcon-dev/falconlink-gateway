# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from falcon_gateway.outbox import Outbox


class OutboxTests(unittest.TestCase):
    def test_restart_backoff_scope_and_ack(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "winners.sqlite3"
            def reopen(coin="esf", key="key", wallet="miner"):
                return Outbox(path, coin, key, wallet)
            proof = bytes(32)
            with patch("falcon_gateway.outbox.time.time", return_value=100):
                reopen().add(proof, 42, b"raw", b"packet", b"ticket")
                reopen().add(proof, 42, b"other", b"other", b"")
                self.assertIsNone(reopen().next())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch("falcon_gateway.outbox.time.time", return_value=121):
                for other in [reopen("xbtc"), reopen(key="other"), reopen(wallet="other")]:
                    self.assertIsNone(other.next())
                    other.ack(proof)
                expected = (proof, 42, b"raw", b"packet", b"ticket")
                self.assertEqual(reopen().next(), expected)
                self.assertIsNone(reopen().next())
            self.assertEqual(reopen().next(), expected)
            reopen().ack(proof)
            reopen().ack(proof)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM winners").fetchone()[0], 0)


class AuxiliaryOutboxTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnected_winner_restarts_and_requires_exact_ack(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from falcon_gateway.merged import Link

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"wins.db"
            gateway = SimpleNamespace(coin="xbt", payout_mode="tides",
                                      outbox=Outbox(path,"xbt","key","main"))
            def restart():
                return Link(gateway, "miner", {"pool_pubkey":"esf-key"})
            link = restart()
            link.broadcast = AsyncMock()
            job = SimpleNamespace(exp=14, aux=SimpleNamespace(height=42,child=SimpleNamespace(target=9)))
            child = SimpleNamespace(ticket=b"T"*32, block=lambda header:header+b"raw")
            with patch("falcon_gateway.merged.local_esf.variant",return_value=(None,b"C"*164,child)):
                with patch("falcon_gateway.outbox.time.time",return_value=100):
                    link.submit(job,b"H"*164,"worker",7)
            await asyncio.sleep(0)
            link.broadcast.assert_awaited_once()
            gateway.payout_mode="surge"
            self.assertIsNone(restart().outbox.next())
            gateway.payout_mode="tides"
            link=restart()
            link.queue=asyncio.Queue()
            link.rpc=AsyncMock(return_value=42)
            retry=asyncio.create_task(link.retry_winners())
            try:
                packet=await asyncio.wait_for(link.queue.get(),2)
                self.assertEqual(packet,b"o"+child.ticket+b"\x0e"+b"H"*164+b"worker")
            finally:
                retry.cancel()
                await asyncio.gather(retry,return_exceptions=True)
            proof=(7).to_bytes(32,"big")
            for key,expected in [(bytes(32),1),(proof,0)]:
                channel=AsyncMock()
                channel.receive.side_effect=[(5,b"p"+key),ConnectionError()]
                with self.assertRaises(ConnectionError):
                    await link.receive(channel)
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM winners").fetchone()[0],expected)
