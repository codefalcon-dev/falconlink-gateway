# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""FalconLink: encrypted DATUM v1 transport. One reader per channel."""

import secrets
import struct

import mmh3
from nacl.public import Box, PrivateKey, PublicKey, SealedBox
from nacl.signing import SigningKey, VerifyKey

from . import __version__


def u32(n):
    return struct.pack("<I", n & 0xFFFFFFFF)


def step(n):
    return mmh3.hash(u32(n), 0xB10CFEED, signed=False)


def check(condition):
    if not condition:
        raise ValueError("Invalid protocol data")


class Identity:
    def __init__(self, seed=None):
        seed = seed or secrets.token_bytes(64)
        check(len(seed) == 64)
        self.sign = SigningKey(seed[:32])
        self.secret = PrivateKey(seed[32:])
        self.public = bytes(self.sign.verify_key) + bytes(self.secret.public_key)

    def signed(self, data):
        return data + self.sign.sign(data).signature


def verified(key, data):
    check(len(data) >= 64)
    return VerifyKey(key[:32]).verify(data[:-64], data[-64:])


class Channel:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.session = Identity()
        self.tx = self.rx = 0xDC871829

    async def frame(self, cmd, flags, data):
        check(0 < len(data) < 1 << 22)
        self.writer.write(u32(self.tx ^ (cmd << 27 | flags << 24 | len(data))) + data)
        self.tx = step(self.tx)
        await self.writer.drain()

    async def read(self, limit):
        header = int.from_bytes(await self.reader.readexactly(4), "little") ^ self.rx
        self.rx = step(self.rx)
        length = header & 0xFFFFFF
        check(0 < length <= limit or header == 1 << 27)
        return header >> 27, header >> 24 & 7, await self.reader.readexactly(length)

    def init(self, nk, client, peer, server):
        self.server = server
        self.peer = peer
        self.box = Box(self.session.secret, PublicKey(peer[32:64]))
        n = (nk - 42) ^ int.from_bytes(client[7:11], "little")
        words = []
        for _ in range(6):
            word = step(n - 42)
            words.append(word)
            n = ~word

        def nonce(mask):
            return int.from_bytes(b"".join(u32(x ^ mask) for x in words), "little")

        self.tx, self.rx = step(nk), step(~nk)
        self.outgoing, self.incoming = nonce(0x57575757), nonce(0)
        if server:
            self.tx, self.rx = self.rx, self.tx
            self.outgoing, self.incoming = self.incoming, self.outgoing

    async def connect(self, key):
        check(len(key) == 64)
        identity = Identity()
        self.validation_key = bytes(
            a ^ b ^ 0x55 for a, b in zip(identity.public[:16], key[:16])
        )
        pair = identity.public + self.session.public
        nk = secrets.randbits(32)
        data = (
            pair
            + b"FalconLink-Gateway/"
            + __version__.encode()
            + b"\0\xfe"
            + u32(nk)
            + secrets.token_bytes(128)
        )
        await self.frame(
            1, 3, SealedBox(PublicKey(key[32:])).encrypt(identity.signed(data))
        )
        self.rx = step(~nk)
        cmd, flags, response = await self.read(4096)
        check((cmd, flags) == (2, 3))
        reply = verified(key, SealedBox(self.session.secret).decrypt(response))
        check(reply[:128] == pair and len(reply) >= 193)
        mask = self.rx
        self.init(nk, pair[64:], reply[128:192], False)
        self.rx = mask
        return reply[192:].split(b"\0")[0].decode(errors="replace")

    async def accept(self, identity, coin="xbt", capabilities=b""):
        cmd, flags, data = await self.read(4096)
        check((cmd, flags) == (1, 3))
        plain = SealedBox(identity.secret).decrypt(data)
        hello = verified(plain, plain)
        end = hello.index(b"\0", 128)
        check(hello[end + 1] == 254)
        (nk,) = struct.unpack_from("<I", hello, end + 2)
        self.init(nk, hello[64:128], hello[64:128], True)
        reply = (
            hello[:128]
            + self.session.public
            + b"FalconLink/1 "
            + coin.encode("ascii")
            + capabilities
            + b"\0"
        )
        await self.frame(
            2, 3, SealedBox(PublicKey(self.peer[32:])).encrypt(identity.signed(reply))
        )

        # DRS clients require a v3 configuration even on classic framing.
        return hello[end + 6:end + 10] == b"DRS\x01"

    async def send(self, data, cmd=5):
        if self.server:
            data = self.session.signed(data)
        body = self.box.encrypt(data, self.outgoing.to_bytes(24, "little")).ciphertext
        self.outgoing += 1
        await self.frame(cmd, 4 | self.server, body)

    async def receive(self):
        cmd, flags, body = await self.read((1 << 22) - 1)
        if (cmd, flags, body) == (1, 0, b""):
            return cmd, body
        check(flags in (4, 5))
        data = self.box.decrypt(body, self.incoming.to_bytes(24, "little"))
        self.incoming += 1
        if flags == 5:
            data = verified(self.peer, data)
        elif not self.server:
            check(data[:1] != b"\x99")
        return cmd, data
