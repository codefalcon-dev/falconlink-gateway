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
