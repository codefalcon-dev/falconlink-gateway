# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
import asyncio
import unittest
from unittest.mock import patch

from falcon_gateway.gateway import Gateway, reports_enabled
from falcon_gateway.ui import POOL_PRESETS
from falcon_gateway.wire import Channel, Identity
from falcon_gateway.work import Job, parse_config, split, validation

TEMPLATE = {
    "height": 987669,
    "bits": "1900b636",
    "target": "b636" + "00" * 22,
    "version": 0xA0000000,
    "coinbasevalue": 312500000,
    "previousblockhash": "12" * 32,
    "curtime": 1798305346,
    "transactions": [],
}
CONFIG = (b"\0\x14" + bytes(20), bytes(4), b"/pool.codefalcon.dev/", 14)


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def test_public_ip(self):
        from falcon_gateway.ui import public_address
        self.assertEqual(public_address(" 8.8.8.8\n"), "8.8.8.8")
        self.assertEqual(public_address("2606:4700:4700::1111"), "2606:4700:4700::1111")
        for value in ("", "127.0.0.1", "192.168.1.1", "100.64.0.1", "::1", "ff02::1", "not an IP"):
            self.assertIsNone(public_address(value))

    def test_node_software(self):
        from falcon_gateway.gateway import node_software
        for agent, expected in [
            ("/Satoshi:29.5.1/Knots:20260508/Plumb:18/", "Satoshi 29.5.1 · Knots 20260508 · Plumb 18"),
            ("/Satoshi:29.4.1/Knots:3-xbtc/", "Satoshi 29.4.1 · Knots 3-xbtc"),
            ("/FJARCODE:30.0.5(private comment)/", "FJARCODE 30.0.5"),
            ("/BitcoinIII:31.1.4/", "BitcoinIII 31.1.4"),
            ("<invalid>", None), (None, None),
        ]:
            self.assertEqual(node_software({"subversion": agent}), expected)

    async def test_node_version_failure_does_not_stop_mining(self):
        g = Gateway(dict(mining=dict(coin="xbt", pool_address="example")))
        with patch.object(g, "rpc", side_effect=[{"subversion": "/Example:1.2/"}, ValueError()]) as rpc:
            with patch("falcon_gateway.gateway.asyncio.sleep", side_effect=asyncio.CancelledError) as sleep:
                for expected, delay in [("Example 1.2", 300), (None, 60)]:
                    with self.assertRaises(asyncio.CancelledError):
                        await g.watch_node_version("esf_node")
                    self.assertEqual(g.node_versions["esf_node"], expected)
                    sleep.assert_awaited_with(delay)
                rpc.assert_called_with("getnetworkinfo", section="esf_node")
                self.assertNotIn("bitcoind", g.node_versions)

    async def test_drs_only_at_hello_extension_boundary(self):
        from nacl.public import SealedBox
        from unittest.mock import AsyncMock
        server, client = Identity(), Identity()
        for padding, drs in ((b"DRS\x01\x02", True), (b"xDRS\x01", False), (bytes(128), False)):
            channel = Channel(None, None)
            hello = client.public + Identity().public + b"Gateway\0\xfe" + bytes(4) + padding
            payload = SealedBox(server.secret.public_key).encrypt(client.signed(hello))
            channel.read = AsyncMock(return_value=(1, 3, payload))
            channel.frame = AsyncMock()
            self.assertIs(await channel.accept(server), drs)

    async def test_many_workers_one_address(self):
        from contextlib import ExitStack
        import json
        wallet = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
        other = "1BitcoinEaterAddressDontSendf59kuE"
        g = Gateway(dict(mining=dict(coin="xbt", pool_address=wallet)))
        server = await asyncio.start_server(g.miner, "127.0.0.1", 0)
        self.addCleanup(server.close)
        with ExitStack() as clients:
            async def login(name):
                reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
                clients.callback(writer.close)
                for i, (method, params) in enumerate([("subscribe", []), ("authorize", [name, "x"])]):
                    writer.write(json.dumps(dict(method="mining."+method, id=i, params=params)).encode()+b"\n")
                    result = json.loads(await asyncio.wait_for(reader.readline(), 2))["result"]
                return result

            self.assertEqual(await asyncio.gather(login(wallet+".one"), login(wallet+".two"),
                                                  login(other+".three")), [True, True, False])
            self.assertCountEqual(g.workers.values(), ["one", "two"])

    def test_local_esf_rejects_invalid_templates_and_splits(self):
        from falcon_gateway import local_esf
        tip = dict(TEMPLATE, mintime=TEMPLATE["curtime"]-1,
                   default_witness_commitment="6a24aa21a9ed"+"ab"*32)
        packet = local_esf.offer(tip)
        for invalid in (packet[:-1], packet+b"x", packet[:1]+bytes(32)+packet[33:]):
            with self.assertRaises(ValueError):
                local_esf.read_offer(invalid, tip)
        value = tip["coinbasevalue"]
        split = local_esf.assignment(bytes(32), bytes(32), [(value, CONFIG[0])])
        with self.assertRaises(ValueError):
            local_esf.read_assignment(split, value)

    async def test_esf_addresses_use_separate_cache_without_rpc(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        g = Gateway(dict(mining=dict(coin="xbt", pool_address="example")))
        g.call = AsyncMock(return_value={"address": "primary"})
        g.aux_link = SimpleNamespace(rpc=AsyncMock(return_value={"address": "auxiliary"}))
        script = "76a914" + "01" * 20 + "88ac"
        job = SimpleNamespace(payouts=[{"script": script}])
        for _ in range(2):
            await g.resolve_addresses(job)
            await g.resolve_addresses(job, auxiliary=True)
        self.assertEqual(g.addresses[script], "primary")
        self.assertEqual(g.esf_addresses[script], "MXL56V3SGKVq6ajPT17P5kP56R4PgXQdqJ")
        g.aux_link.rpc.assert_not_awaited()
        g.call.assert_awaited_once_with("decodescript", script)

    def test_esf_witness_addresses(self):
        from falcon_gateway.local_esf import payout_address
        self.assertEqual(payout_address("0014" + "11" * 20), "esf1qzyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3lwdd4l")
        self.assertEqual(payout_address("5120" + "12" * 32), "esf1pzgfpyysjzgfpyysjzgfpyysjzgfpyysjzgfpyysjzgfpyysjzgfq0ate4u")
        self.assertIsNone(payout_address("6a021234"))
        self.assertIsNone(payout_address("0014abcd"))

    def test_optional_merged_settings(self):
        import json
        from pathlib import Path
        from falcon_gateway.ui import safe_config, updated
        config = json.loads(Path("falcon_gateway/defaults.txt").read_text())
        form = safe_config(config)
        form.update(POOL_PRESETS["xbtc"], coin="xbtc", wallet="1BoatSLRHtKNngkdXEeobR76b53LETtpyT",
                    rpcpassword="example", esf_address="MXL56V3SGKVq6ajPT17P5kP56R4PgXQdqJ")
        with self.assertRaises(ValueError):
            updated(config, form)
        form.update(esf_rpcurl="http://127.0.0.1:18482", esf_rpcuser="test", esf_rpcpassword="secret")
        saved = updated(config, form)
        self.assertEqual(safe_config(saved)["payout_mode"], "tides")
        ports = updated(saved, dict(safe_config(saved), zmq_port="28374", esf_zmq_port="28344"))
        self.assertEqual(safe_config(ports)["zmq_port"], 28374)
        self.assertEqual(safe_config(ports)["esf_zmq_port"], 28344)
        surge = updated(saved, dict(safe_config(saved), payout_mode="surge"))
        self.assertEqual(Gateway(surge).payout_mode, "surge")
        self.assertEqual(surge["falconlink"], dict(saved["falconlink"], pool_port=28927))
        self.assertEqual(updated(surge, dict(safe_config(surge), payout_mode="tides"))["falconlink"], saved["falconlink"])
        for ticker, port in (("xbt", 28925), ("xbtc", 28927), ("esf", 28928)):
            old = dict(config, mining=dict(coin=ticker, payout_mode="surge", pool_address="example"),
                       falconlink=dict(POOL_PRESETS[ticker], pool_host="192.168.1.2"))
            self.assertEqual(Gateway(old).cfg["falconlink"], dict(old["falconlink"], pool_port=port))
        with self.assertRaises(ValueError):
            updated(saved, dict(safe_config(saved), payout_mode="unknown"))
        self.assertNotIn("secret", str(safe_config(saved)))
        self.assertEqual(updated(saved, safe_config(saved))["esf_node"], saved["esf_node"])
        with self.assertRaises(ValueError):
            updated(saved, dict(safe_config(saved), esf_rpcurl="http://127.0.0.1:18483"))
        self.assertEqual(Gateway(updated(config, form)).aux_wallet, form["esf_address"])
        for bad in (dict(coin="xbt"), dict(esf_address=form["wallet"]), dict(pool_port=1234)):
            with self.assertRaises(ValueError):
                updated(config, {**form, **bad})
        from falcon_gateway.ui import LEGACY_XBT_MERGED
        merged = updated(config, {**form, **POOL_PRESETS["xbt"], "coin":"xbt"})
        self.assertEqual(Gateway(merged).aux_wallet, form["esf_address"])
        old = dict(merged, falconlink=dict(LEGACY_XBT_MERGED, pool_host="192.168.1.2"))
        self.assertEqual(Gateway(old).cfg["falconlink"], dict(POOL_PRESETS["xbt"], pool_host="192.168.1.2"))
        self.assertEqual(old["falconlink"]["pool_port"], 28919)
        old["falconlink"]["pool_pubkey"] = "00"*64
        with self.assertRaises(ValueError):
            Gateway(old)
        form.pop("esf_address")
        self.assertFalse(Gateway(updated(config, form)).aux_wallet)

    def test_merged_job_is_bound_to_difficulty(self):
        from falcon_gateway.merged import Auxiliary
        from falcon_gateway.wire import u32
        packet = bytes([102])+u32(55200)+(1 << 196).to_bytes(32, "big")+bytes([11])
        packet += b"".join(bytes([i])*32 for i in range(11,53))
        aux = Auxiliary.parse(packet)
        with self.assertRaises(ValueError):
            Auxiliary.parse(packet[:-1])
        original = Job(TEMPLATE, CONFIG, (1, []), 1)
        merged = Job(TEMPLATE, CONFIG, (1, []), 1, aux=aux)
        for job in [merged, merged.with_exponent(15)]:
            args = (bytes(12), bytes(8), bytes(8))
            self.assertEqual(job.proof(*args)[1][-32:], aux.commitments[job.exp])
            self.assertNotEqual(job.hook, original.hook)
            self.assertTrue(job.share("test", *args, False).endswith(b"\x04"+job.rhs+b"\xfe"))
        self.assertEqual(original.rhs, bytes(32))

    def test_pinned_lan_reports(self):
        for coin, preset in POOL_PRESETS.items():
            self.assertTrue(reports_enabled(coin, preset))
            for host in ("10.1.2.3", "172.31.0.1", "192.168.1.2"):
                lan = dict(preset, pool_host=host)
                self.assertTrue(reports_enabled(coin, lan))
                self.assertFalse(reports_enabled(coin, dict(lan, pool_port=1)))
                self.assertFalse(reports_enabled(coin, dict(lan, pool_pubkey="")))
            for host in ("172.32.0.1", "127.0.0.1", "other.example", "10.1.2.3.example"):
                self.assertFalse(reports_enabled(coin, dict(preset, pool_host=host)))

    def test_pool_fee_label_uses_actual_satoshis(self):
        template = {**TEMPLATE, "coinbasevalue": 312871915}
        for net, label in [
            (309743196, "Pool fee"),
            (309743195, "Pool output"),
            (0, "Pool output"),
        ]:
            with self.subTest(net=net):
                outputs = [(net, b"\x00\x14" + bytes(20))] if net else []
                job = Job(template, CONFIG, (1, outputs), 1)
                self.assertEqual(job.payouts[-1]["role"], label)
                self.assertEqual(
                    job.payouts[-1]["sats"], template["coinbasevalue"] - net
                )

    async def test_channel(self):
        pool = Identity()

        async def peer(reader, writer):
            try:
                server = Channel(reader, writer)
                await server.accept(pool)
                for i in range(4):
                    cmd, data = await server.receive()
                    await server.send(data, cmd)
            finally:
                writer.close()

        server = await asyncio.start_server(peer, "127.0.0.1", 0)
        async with server, asyncio.timeout(3):
            client = Channel(
                *await asyncio.open_connection(
                    "127.0.0.1", server.sockets[0].getsockname()[1]
                )
            )
            await client.connect(pool.public)
            for i in range(4):
                await client.send(bytes([i]))
                self.assertEqual(await client.receive(), (5, bytes([i])))
            client.writer.close()
            await client.writer.wait_closed()

    def test_bad_data(self):
        for malformed in (b"", b"\x99\1", bytes(256)):
            with self.assertRaises(ValueError):
                parse_config(malformed)
            with self.assertRaises(ValueError):
                split(malformed, 100)

    async def test_low_difficulty_not_relayed(self):
        g = Gateway({"mining": {"pool_address": "test"}})
        g.jobs[1] = Job(TEMPLATE, CONFIG, (1, []), 1)
        with self.assertRaises(ValueError):
            await g.submit(bytes(4), ["test", "1", "00" * 8, "00" * 8, "00" * 8])
        self.assertEqual(g.counters["submitted"], 0)
        self.assertEqual(g.share_stats["local_bad"], [1, 1 << g.jobs[1].exp])
        self.assertEqual(g.share_stats["pool_bad"], [0, 0])

    def test_per_miner_vardiff_and_retained_jobs(self):
        from falcon_gateway.gateway import VarDiff

        with patch("falcon_gateway.gateway.time.monotonic") as clock:
            clock.return_value = 0
            fast, slow = VarDiff(11), VarDiff(11)
            jobs = {}
            for i in range(1, 5):
                jobs[i] = Job(TEMPLATE, (*CONFIG[:3], 11), (1, []), i)
            first = fast.assign(jobs[1], jobs)
            slow.assign(jobs[1], jobs)
            fast.work = 2048 * 30
            clock.return_value = 31
            second = fast.assign(jobs[2], jobs)
            self.assertEqual(second.exp, 12)
            self.assertEqual(slow.assign(jobs[2], jobs).exp, 11)
            self.assertEqual(fast.jobs[1].exp, 11)
            self.assertIs(first, jobs[1])
            self.assertNotEqual(second.hook, jobs[2].hook)
            self.assertEqual(second.coinbase[second.at], 12)
            self.assertEqual(
                second.share("test", bytes(12), bytes(8), bytes(8), False)[4], 12
            )
            fast.work = 9 * 4096
            clock.return_value = 122
            self.assertEqual(fast.assign(jobs[3], jobs).exp, 12)
            clock.return_value = 214
            self.assertEqual(fast.assign(jobs[4], {4: jobs[4]}).exp, 11)
            self.assertEqual(list(fast.jobs), [4])
            self.assertEqual(slow.assign(jobs[4], jobs).exp, 11)

    async def test_stale_offer_retry_is_native_only(self):
        from unittest.mock import AsyncMock

        for native in (True, False):
            g = Gateway({"mining": {"pool_address": "test"}})
            g.native = native
            g.allocation = asyncio.get_running_loop().create_future()
            g.channel = AsyncMock()
            g.channel.receive.side_effect = [
                (5, b"\xf9"),
                (5, b"\x11split"),
                ConnectionError(),
            ]
            with self.assertRaises(ConnectionError):
                await g.read_pool()
            self.assertTrue(g.refresh.is_set())
            self.assertEqual(g.allocation.result(), None if native else b"\x11split")

    async def test_restart_resets_session_only(self):
        from falcon_gateway.gateway import Controller

        ctrl = Controller(None, {"mining": {"pool_address": ""}})
        old = ctrl.gateway
        old.counters["accepted"] = 17
        await ctrl.restart()
        try:
            self.assertIsNot(old, ctrl.gateway)
            self.assertEqual(ctrl.gateway.cfg, old.cfg)
            self.assertEqual(ctrl.gateway.counters["accepted"], 0)
        finally:
            await ctrl.stop()

    def test_header(self):
        with patch("falcon_gateway.work.token_bytes", side_effect=lambda n: bytes(n)):
            j = Job(TEMPLATE, CONFIG, (1, []), 1)
        proof, header = j.proof(bytes(12), bytes(8), bytes(8))
        self.assertEqual(len(header), 164)
        self.assertEqual(j.notify(True)[6], "1b03ffff")
        self.assertEqual(j.coinbase[j.at], 14)
        self.assertEqual(
            validation(b"\x50\x12\x01", {1: j}, bytes(16)), b"\x50\x92\x01\x01\0\0\xfe"
        )
        self.assertNotEqual(proof, j.proof(bytes(12), bytes(8), bytes(range(8)))[0])


class AlgorithmTests(unittest.TestCase):
    def test_fjar_diff_one_work(self):
        from falcon_gateway.work import share_unit

        target = share_unit("fjar")
        self.assertEqual(target, 0xffff << 208)
        self.assertAlmostEqual((1 << 256) / target * 21 / 600 / 1e6, 150.326149, places=5)
        self.assertEqual(share_unit("xbt"), 1 << 224)

    def test_fjar_commitment_does_not_enable_witness(self):
        from falcon_gateway.work import ClassicJob, digest
        commitment = "6a24aa21a9ed" + "ab" * 32
        template = dict(TEMPLATE, version=0x20001000, default_witness_commitment=commitment)
        for coin in ("fjar", "btc"):
            job = ClassicJob(template, CONFIG, (1, []), 3, coin)
            extra = bytes(range(12))
            _, header = job.proof(extra, bytes(4), bytes(4))
            raw = job.block(header, extra)[81:]
            self.assertIn(bytes.fromhex(commitment), raw)
            self.assertEqual(raw[4:6] == bytes([0, 1]), coin == "btc")
            if coin == "fjar":
                self.assertEqual(raw, job.b1 + extra + job.b2)
                self.assertEqual(digest(raw), header[36:68])

    def test_classic_headers(self):
        from hashlib import sha3_256, sha256

        from falcon_gateway.work import ClassicJob

        t = {**TEMPLATE, "version": 0x20000000}
        for coin in ("btc", "fjar"):
            job = ClassicJob(t, CONFIG, (1, []), 3, coin)
            extra = bytes(range(12))
            clock = bytes.fromhex("81058065")
            nonce = bytes.fromhex("abcdef01")
            score, header = job.proof(extra, clock, nonce)
            self.assertEqual(len(header), 80)
            self.assertEqual(header[68:72], clock)
            self.assertEqual(header[-4:], nonce)
            h = header
            for _ in range(2 if coin == "btc" else 3):
                h = (sha256 if coin == "btc" else sha3_256)(h).digest()
            self.assertEqual(score, int.from_bytes(h, "little"))
            self.assertEqual(job.notify(True)[5], "20000000")
            self.assertEqual(job.share("worker", extra, clock, nonce, False)[0], 97)

    def test_profile_is_pinned(self):
        with self.assertRaises(KeyError):
            Gateway({"mining": {"coin": "invalid", "pool_address": "wallet"}})


class SettingsTests(unittest.TestCase):
    def test_fjar_default_difficulty(self):
        import json
        from pathlib import Path
        from falcon_gateway.gateway import Gateway
        from falcon_gateway.ui import POOL_PRESETS, safe_config, updated

        cfg = json.loads(Path("falcon_gateway/defaults.txt").read_text())
        cfg["bitcoind"]["rpcpassword"] = "local-test"
        cfg["stratum"].pop("difficulty")
        self.assertEqual(safe_config(cfg)["difficulty"], 2048)
        cfg["mining"].update(coin="fjar", pool_address="fjarcode:zvqqzqsrqszsvpcgpy9qkrqdpc83qygjzv2p29shrqv35xcur50p7vef4ullh")
        cfg["falconlink"] = POOL_PRESETS["fjar"].copy()
        self.assertEqual(Gateway(cfg).difficulty, 1)
        form = safe_config(cfg)
        self.assertEqual(form.pop("difficulty"), 1)
        self.assertEqual(updated(cfg, form)["stratum"]["difficulty"], 1)
        self.assertEqual(Gateway(updated(cfg, dict(form, difficulty=8))).difficulty, 8)

    def test_saved_secret_does_not_follow_another_host(self):
        import json
        from pathlib import Path

        from falcon_gateway.ui import safe_config, updated

        cfg = json.loads(Path("falcon_gateway/defaults.txt").read_text())
        cfg["bitcoind"]["rpcpassword"] = "local-test"
        public = safe_config(cfg)
        self.assertNotIn("local-test", json.dumps(public))
        public["wallet"] = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
        self.assertEqual(updated(cfg, public)["bitcoind"]["rpcpassword"], "local-test")
        public["rpcurl"] = "http://localhost:1234"
        with self.assertRaises(ValueError):
            updated(cfg, public)

    def test_version(self):
        from falcon_gateway import __version__

        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")


class HashrateTests(unittest.TestCase):
    def test_window(self):
        from falcon_gateway.gateway import Hashrate

        with patch("falcon_gateway.gateway.time.monotonic") as clock:
            clock.return_value = 0
            rate = Hashrate()
            self.assertEqual(rate.rate(), 0)
            rate.add(100)
            rate.add(200)
            clock.return_value = 10
            rate.add(600)
            self.assertEqual(rate.rate(), 90)
            clock.return_value = 600
            self.assertEqual(rate.rate(), 1)
            clock.return_value = 610
            self.assertEqual(rate.rate(), 0)


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_payout_address_formats(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        g = Gateway({"mining": {"pool_address": "test"}})
        g.call = AsyncMock(
            side_effect=[
                {"address": "modern"},
                {"addresses": ["legacy"]},
                {"addresses": ["a", "b"]},
            ]
        )
        await g.resolve_addresses(
            SimpleNamespace(payouts=[{"script": s} for s in ("00", "01", "02", "00")])
        )
        self.assertEqual(g.addresses, {"00": "modern", "01": "legacy"})
        self.assertEqual(g.call.await_count, 3)

    def test_optional_lock_and_difficulty(self):
        import base64
        import json
        from pathlib import Path

        from falcon_gateway.ui import authorized, safe_config, updated

        config = json.loads(Path("falcon_gateway/defaults.txt").read_text())
        self.assertTrue(authorized(config, None))
        form = safe_config(config)
        self.assertEqual(form["difficulty"], 2048)
        form.update(
            wallet="1BoatSLRHtKNngkdXEeobR76b53LETtpyT",
            rpcpassword="example",
            difficulty="4096",
            new_password="example-lock",
        )
        self.assertEqual(form["miner_tag"], "FalconLink")
        with self.assertRaises(ValueError):
            updated(config, {**form, "miner_tag": "X" * 33})
        form["miner_tag"] = "CodeMaster"
        locked = updated(config, form)
        self.assertEqual(Gateway(locked).miner_tag, "CodeMaster")
        self.assertEqual(Gateway(locked).difficulty, 4096)
        self.assertNotIn("example-lock", json.dumps(locked))
        self.assertFalse(authorized(locked, None))
        self.assertTrue(authorized(locked, base64.b64encode(b"example-lock").decode()))
        self.assertFalse(authorized(locked, base64.b64encode(b"wrong").decode()))
        form.update(new_password="", remove_password=True)
        self.assertTrue(authorized(updated(locked, form), None))
        for n in (0, -1, 1024, 0.00001, 1 << 53):
            with self.assertRaises(ValueError):
                updated(config, {**form, "difficulty": n})
