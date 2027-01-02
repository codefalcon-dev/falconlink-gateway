# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
import json
import unittest
from pathlib import Path

from falcon_gateway.gateway import Gateway, VarDiff
from falcon_gateway.miner_info import catalog, discovery
from falcon_gateway.ui import POOL_PRESETS, SURGE_PORTS
from falcon_gateway.work import ClassicJob, validate_algorithm, wire_unit, share_unit
from test_gateway import TEMPLATE, CONFIG


class Profiles(unittest.TestCase):
    def test_public_manifest_matches_gateway(self):
        self.assertEqual(catalog(), json.loads(Path('docs/miner-profiles.json').read_text()))

    def test_solo_presets_and_custom_endpoints(self):
        from falcon_gateway.ui import SOLO_PORTS, payout_endpoint
        self.assertEqual(SOLO_PORTS, dict(xbt=28935, fjar=28936, xbtc=28937, esf=28938, bc3=28939))
        for coin, port in SOLO_PORTS.items():
            preset = POOL_PRESETS[coin]
            solo = payout_endpoint(coin, "solo", preset)
            self.assertEqual(solo, dict(preset, pool_port=port))
            self.assertEqual(payout_endpoint(coin, "tides", solo), preset)
            self.assertEqual(payout_endpoint(coin, "surge", solo)["pool_port"], SURGE_PORTS[coin])
            custom = dict(preset, pool_port=3333)
            self.assertEqual(payout_endpoint(coin, "solo", custom), custom)
            with self.assertRaises(ValueError):
                payout_endpoint(coin, "unknown", preset)

    def test_discovery_is_public_only(self):
        for coin in ('bc3','fjar'):
            for mode in ('tides','surge','solo'):
                gateway=Gateway(dict(mining=dict(coin=coin,pool_address='PRIVATE_ADDRESS',payout_mode=mode),
                                     bitcoind=dict(rpcpassword='SECRET'),stratum=dict(listen_port=3333),
                                     falconlink=POOL_PRESETS[coin]))
                data=discovery(gateway)
                self.assertNotIn('SECRET',json.dumps(data))
                self.assertNotIn('PRIVATE_ADDRESS',json.dumps(data))
                self.assertEqual(data['active']['ticker'],coin.upper())
                self.assertEqual(data['active']['payout_mode'],mode)
                self.assertFalse(data['active']['ready'])
                self.assertEqual(data['profiles'][coin]['gateway_outbound_tcp'][mode],
                                 gateway.cfg['falconlink']['pool_port'])
                self.assertEqual(SURGE_PORTS[coin],POOL_PRESETS[coin]['pool_port']+10)

    def test_bc3_target_and_activation(self):
        with self.assertRaises(ValueError):
            validate_algorithm('bc3',TEMPLATE)
        t=dict(TEMPLATE,version=0x20000800)
        validate_algorithm('bc3',t)
        job=ClassicJob(t,(*CONFIG[:3],0),(1,[]),1,'bc3')
        control=VarDiff(0,initial=.0008,minimum=.0001,coin='bc3')
        variant=control.assign(job,{1:job})
        self.assertEqual(variant.exp,3)
        self.assertEqual(variant.b1[variant.at],3)
        self.assertEqual(wire_unit('bc3')>>3,share_unit('btc')*1250)
