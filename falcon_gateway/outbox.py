# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Crash-safe winning submissions. No RPC credentials or ordinary shares."""
import asyncio
import logging
import os
import sqlite3
import time
from contextlib import closing
from struct import pack

import requests

log = logging.getLogger(__name__)


class Outbox:
    def __init__(self, path, coin, pubkey, wallet):
        self.path = path
        self.scope = ":".join((coin, pubkey.lower(), wallet))

    def connect(self):
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        db = sqlite3.connect(self.path, timeout=2)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS winners(
            scope TEXT, proof BLOB, height INTEGER, raw BLOB, packet BLOB, ticket BLOB,
            due INTEGER, attempts INTEGER DEFAULT 0, PRIMARY KEY(scope,proof))""")
        return db

    def add(self, proof, height, raw, packet, ticket):
        with closing(self.connect()) as db, db:
            db.execute("""INSERT OR IGNORE INTO winners
                (scope,proof,height,raw,packet,ticket,due) VALUES(?,?,?,?,?,?,?)""",
                (self.scope, proof, height, raw, packet, ticket, int(time.time()) + 20))

    def ack(self, proof):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM winners WHERE scope=? AND proof=?", (self.scope, proof))

    def next(self):
        if not self.path.exists():
            return
        with closing(self.connect()) as db, db:
            now = int(time.time())
            row = db.execute("""SELECT proof,height,raw,packet,ticket,attempts FROM winners
                WHERE scope=? AND due<=? ORDER BY due LIMIT 1""", (self.scope, now)).fetchone()
            if row:
                db.execute("""UPDATE winners SET due=?,attempts=attempts+1
                    WHERE scope=? AND proof=?""",
                    (now + min(300, 10 << min(row[-1], 5)), self.scope, row[0]))
                return row[:-1]


def listed(coin, proof):
    # Legacy DATUM has no cross-session share acknowledgements. Only trust
    # the configured CodeFalcon pool's own published, confirmed block list.
    response = requests.get(f"https://pool.codefalcon.dev/api/v1/pools/{coin}/blocks",
                            params={"mode": "FALCONLINK", "limit": 100},
                            timeout=6, allow_redirects=False)
    response.raise_for_status()
    data = response.json()
    return data["coin"] == coin and any(
        row["block_hash"] == proof.hex() and row["confirmations"] > 0
        for row in data["data"]
    )


async def drain(gateway):
    from .ui import POOL_PRESETS
    queue = gateway.outbox
    while True:
        try:
            row = await asyncio.to_thread(queue.next)
            if row:
                proof, height, raw, packet, ticket = row
                tip = await gateway.call("getblockcount")
                if tip < height:
                    if tip == height - 1:
                        await gateway.call("submitblock", raw.hex())
                elif await gateway.call("getblockhash", height) == proof.hex():
                    if ticket and gateway.recovery and gateway.pool_config:
                        await gateway.channel.send(b"\x63" + proof + pack("<I", len(ticket)) + ticket + packet)
                    elif not ticket and gateway.cfg["falconlink"]["pool_pubkey"] == POOL_PRESETS[gateway.coin]["pool_pubkey"]:
                        if await asyncio.to_thread(listed, gateway.coin, proof):
                            await asyncio.to_thread(queue.ack, proof)
                            log.info("Confirmed legacy block on pool: %s", proof.hex())
                elif tip - height >= 4320:
                    log.warning("Retiring non-canonical block %s after 4320 blocks", proof.hex())
                    await asyncio.to_thread(queue.ack, proof)
        except Exception as exc:
            log.warning("Winning submission retained for retry (%s)", type(exc).__name__)
        await asyncio.sleep(3)
