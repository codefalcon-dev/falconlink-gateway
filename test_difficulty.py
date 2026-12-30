# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Offline Stratum sessions with fixture jobs and a simulated pool ACK."""
import asyncio
import json
import unittest
from unittest.mock import patch

from falcon_gateway.difficulty import fixed_request, settings
from falcon_gateway.gateway import Gateway, VarDiff
from falcon_gateway.work import ClassicJob, share_unit
from test_gateway import TEMPLATE, CONFIG


def fjar(index):
    return ClassicJob(dict(TEMPLATE, version=0x20000000), (*CONFIG[:3], 0),
                      (1, []), index, 'fjar')


class DifficultyTests(unittest.IsolatedAsyncioTestCase):
    def test_inputs(self):
        self.assertEqual(fixed_request("x,d=0.0001"), .0001)
        self.assertEqual(fixed_request("D=8192"), 8192)
        self.assertIsNone(fixed_request("x"))
        for value in ['0', '-1', 'nan', '', '0.00001', '1,d=2', '9999999999999999999']:
            with self.assertRaises(ValueError):
                fixed_request('d='+value)
        for coin in ['fjar','xbt']:
            self.assertEqual(settings(coin,dict(difficulty='0.0001',minimum_difficulty='0.0001')),
                             (.0001,.0001))
            with self.assertRaises(ValueError):
                settings(coin,dict(difficulty=1,minimum_difficulty=2))

    def test_fjar_retarget_preserves_old_work(self):
        jobs = {i:fjar(i) for i in range(4)}
        with patch('falcon_gateway.gateway.time.monotonic',return_value=0) as clock:
            control=VarDiff(0,initial=2,minimum=.0001,coin='fjar')
            fixed=VarDiff(0,fixed=8,coin='fjar')
            first=control.assign(jobs[0],jobs)
            self.assertEqual(first.b1[first.at],1)
            self.assertEqual(first.b1,first.coinbase[:len(first.b1)])
            self.assertEqual(first.share('rig',bytes(12),bytes(4),bytes(4),False)[4],1)
            self.assertEqual(jobs[0].b1[first.at],0)
            clock.return_value=91
            self.assertEqual(control.assign(jobs[1],jobs).exp,0)
            clock.return_value=182
            self.assertEqual(control.assign(jobs[2],jobs).local_target,share_unit('fjar')*2)
            self.assertEqual(control.local[0],2)
            control.work=10
            clock.return_value=215
            self.assertEqual(control.assign(jobs[3],jobs).exp,0)
            self.assertEqual(control.local[3],1)
            self.assertEqual(fixed.assign(jobs[3],jobs).exp,3)

    async def test_real_sv1_authorize_filter_and_relay(self):
        from types import SimpleNamespace
        g=Gateway(dict(mining=dict(coin='fjar',pool_address='TestAddress'),
                       stratum=dict(difficulty=.0001,minimum_difficulty=.0001)))
        g.index=1
        g.jobs[1]=fjar(1)
        packets=[]
        async def send(data):
            packets.append(data)
            next(iter(g.pending.values())).set_result(True)
        g.channel=SimpleNamespace(send=send)
        server=await asyncio.start_server(g.miner,'127.0.0.1',0)
        self.addCleanup(server.close)
        reader,writer=await asyncio.open_connection(*server.sockets[0].getsockname())
        self.addCleanup(writer.close)
        async def read():
            return json.loads(await asyncio.wait_for(reader.readline(),2))
        async def request(method,params):
            writer.write(json.dumps(dict(method='mining.'+method,id=1,params=params)).encode()+b'\n')
            return (await read())['result']
        name='TestAddress.test'
        await request('subscribe',['example'])
        self.assertEqual((await read())['params'],[.0001])
        await read()
        self.assertTrue(await request('authorize',[name,'x']))
        args=[name,'1','00'*8,'00'*4,'01'*4]
        with patch.object(ClassicJob,'proof',return_value=(share_unit('fjar')*2,bytes(80))):
            self.assertTrue(await request('submit',args))
            self.assertFalse(await request('submit',args))
        self.assertEqual(packets,[])
        self.assertEqual(g.counters['accepted'],0)
        self.assertGreater(g.hashrate.rate(),0)
        self.assertTrue(await request('authorize',[name,'d=8']))
        self.assertEqual((await read())['params'],[8])
        self.assertTrue((await read())['params'][-1])
        with patch.object(ClassicJob,'proof',return_value=(share_unit('fjar')//10,bytes(80))):
            self.assertTrue(await request('submit',args))
        self.assertEqual(packets[0][4],3)
        self.assertEqual(g.counters['accepted'],1)
        self.assertEqual(next(iter(g.reports.values()))[-1],'FIXED')
        self.assertTrue(await request('authorize',[name,'x']))
        self.assertEqual((await read())['params'],[.0001])
