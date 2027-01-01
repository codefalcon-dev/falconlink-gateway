# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
import asyncio
import unittest

import zmq
import zmq.asyncio

from falcon_gateway.notifications import BlockFeed
from falcon_gateway.ui import node_settings, merged_display
from types import SimpleNamespace
from unittest.mock import patch


class MergeDisplayTests(unittest.TestCase):
    @patch("falcon_gateway.ui.time.monotonic", return_value=100)
    def test_template_handoff(self, clock):
        old = SimpleNamespace(height=5, commitments={1: b"a"}, child=object())
        job = SimpleNamespace(aux=old)
        new = SimpleNamespace(height=5, commitments={1: b"b"}, received=99, child=object())
        self.assertEqual(merged_display(job, new), (None, "refreshing"))
        clock.return_value = 105
        self.assertEqual(merged_display(job, new), (None, "waiting"))
        job.aux = new
        self.assertEqual(merged_display(job, new), (new.child, "active"))
        self.assertEqual(merged_display(job, None), (None, "waiting"))
        self.assertEqual(merged_display(None, new), (None, "waiting"))
        self.assertEqual(merged_display(SimpleNamespace(aux=None), new), (None, "primary"))


class FeedTests(unittest.IsolatedAsyncioTestCase):
    def test_optional_port(self):
        node = dict(rpcurl="http://127.0.0.1:1234", rpcuser="test", rpcpassword="test")
        self.assertIsNone(BlockFeed(node).stats()["port"])
        saved = node_settings(node, dict(node, zmq_port="28374"))
        self.assertEqual(saved["zmq_port"], 28374)
        self.assertNotIn("zmq_port", node_settings(saved, dict(node, zmq_port="")))
        for bad in ("0", "-1", "65536", "80.5"):
            with self.assertRaises(ValueError):
                node_settings(node, dict(node, zmq_port=bad))

    async def test_handshake_signal_disconnect(self):
        pub = zmq.asyncio.Context.instance().socket(zmq.XPUB)
        port = pub.bind_to_random_port("tcp://127.0.0.1")
        feed = BlockFeed(dict(rpcurl="http://127.0.0.1:1234", zmq_port=port))
        task = asyncio.create_task(feed.run())
        try:
            async with asyncio.timeout(4):
                self.assertEqual(await pub.recv(), b"\x01hashblock")
                while not feed.connected:
                    await asyncio.sleep(.01)
                await pub.send_multipart([b"hashblock", b"bad"])
                await feed.wait(.05)
                self.assertIsNone(feed.last)
                await pub.send_multipart([b"hashblock", bytes(32), bytes(4)])
                await feed.wait(10)
                self.assertIsNotNone(feed.last)
                pub.close(0)
                while feed.connected:
                    await asyncio.sleep(.01)
        finally:
            pub.close(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
