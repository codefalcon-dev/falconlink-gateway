# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""XBT header v2, coinbase and job serialization. No wallet keys required."""

from hashlib import blake2b, sha256
from secrets import token_bytes
from struct import pack

from .wire import check, u32


class Cursor:
    def __init__(self, data):
        self.data = memoryview(data)

    def take(self, n):
        check(0 <= n <= len(self.data))
        part, self.data = self.data[:n], self.data[n:]
        return bytes(part)

    def number(self, n=1):
        return int.from_bytes(self.take(n), "little")

    def field(self):
        return self.take(self.number())


def counted(data):
    return bytes([len(data)]) + data


def compact(n):
    return bytes([n]) if n < 253 else pack("<BH", 253, n)


def digest(data):
    return sha256(sha256(data).digest()).digest()


def tag(name, data):
    return sha256(sha256(name.encode()).digest() * 2 + data).digest()


def branches(t):
    hashes = [None] + [bytes.fromhex(tx["txid"])[::-1] for tx in t["transactions"]]
    path = []
    while len(hashes) > 1:
        if len(hashes) % 2:
            hashes.append(hashes[-1])
        path.append(hashes[1])
        hashes = [None] + [
            digest(hashes[i] + hashes[i + 1]) for i in range(2, len(hashes), 2)
        ]
    return path


def parse_config(data):
    reader = Cursor(data)
    check(reader.take(2) == b"\x99\x01")
    script, pool, label, difficulty = (
        reader.field(),
        reader.take(4),
        reader.field(),
        reader.number(8),
    )
    check(1 <= difficulty <= 2**63 and not difficulty & (difficulty - 1))
    check(reader.take(2) == b"\x00\xfe" and 2 <= len(script) <= 80 and len(label) <= 60)
    return script, pool, label, difficulty.bit_length() - 1


def split(data, value):
    reader = Cursor(data)
    check(reader.number() == 17 and reader.number(8) == value)
    blob = Cursor(reader.take(reader.number(4)))
    ident, outputs = blob.number(), []
    while blob.data:
        sats, script = blob.number(8), blob.field()
        check(sats and 2 <= len(script) <= 80 and len(outputs) < 512)
        outputs.append((sats, script))
    check(sum(x for x, _ in outputs) <= value)
    return ident, outputs


def payment_section(t, fee, outputs):
    remainder = t["coinbasevalue"] - sum(n for n, _ in outputs)
    check(remainder > 0)
    items = outputs + [(remainder, fee)]
    if t.get("default_witness_commitment"):
        items.append((0, bytes.fromhex(t["default_witness_commitment"])))
    return (
        b"\xff" * 4
        + compact(len(items))
        + b"".join(pack("<Q", n) + counted(s) for n, s in items)
        + bytes(4)
    )


def height_push(height):
    return counted(height.to_bytes(height.bit_length() // 8 + 1, "little"))


def block_bytes(header, coinbase, transactions, witness, *, coin=None):
    # FJAR templates may include a commitment output even though peers reject
    # witness serialization. Keep the output (and hence the mined txid) intact.
    if witness and coin != "fjar":
        coinbase = (
            coinbase[:4]
            + b"\0\1"
            + coinbase[4:-4]
            + b"\1\x20"
            + bytes(32)
            + coinbase[-4:]
        )
    return header + compact(len(transactions) + 1) + coinbase + b"".join(transactions)


class Job:
    def __init__(self, t, cfg, allocation, index, ticket=b"", aux=None, *, salt=None):
        self.aux = aux
        fee, pool, label, self.exp = cfg
        self.index, self.t = index, t
        self.prev = bytes.fromhex(t["previousblockhash"])[::-1]
        self.bits = int(t["bits"], 16)
        self.version = t["version"] | 0x80000000
        self.target = int(t["target"], 16)
        self.split_id, outputs = allocation
        self.payouts = [
            {"script": s.hex(), "sats": n, "role": "Wallet"} for n, s in outputs
        ]
        pool_amount = t["coinbasevalue"] - sum(n for n, _ in outputs)
        self.payouts.append(
            {
                "script": fee.hex(),
                "sats": pool_amount,
                "role": "Pool fee"
                if pool_amount > 0 and pool_amount == t["coinbasevalue"] // 100
                else "Pool output",
            }
        )
        self.ticket = ticket
        binding = counted(digest(ticket)[:12]) if ticket else b""
        script = height_push(t["height"]) + binding + counted(label + b"\0")
        salt = token_bytes(4) if salt is None else salt
        check(len(salt) == 4)
        suffix = b"\x07\xff" + salt[:2] + pool + b"\x0e" + salt[2:]
        check(len(script + suffix) + 12 <= 100)
        self.b1 = (
            u32(1)
            + b"\1"
            + bytes(32)
            + b"\xff" * 4
            + bytes([len(script + suffix) + 12])
            + script
            + suffix
        )
        self.at = len(self.b1) - len(suffix) + 1
        self.b2 = payment_section(t, fee, outputs)
        self.path = branches(t)
        self.txs = [bytes.fromhex(x["data"]) for x in t["transactions"]]
        self._commit()

    def with_exponent(self, exp):
        # The exponent is committed in the coinbase, not just a Stratum hint.
        if exp == self.exp:
            return self
        from copy import copy

        variant = copy(self)
        variant.exp = exp
        variant._commit()
        return variant

    def _commit(self):
        t = self.t
        self.coinbase = (
            self.b1[: self.at]
            + bytes([self.exp])
            + self.b1[self.at + 1 :]
            + bytes(12)
            + self.b2
        )
        self.root = digest(self.coinbase)
        for branch in self.path:
            self.root = digest(self.root + branch)
        self.base = u32(self.version) + self.prev + self.root + u32(t["curtime"])
        count = len(self.txs) + 1
        payload = (
            u32(self.version)
            + self.prev[::-1]
            + u32(t["height"])
            + self.root
            + u32(t["curtime"])
            + b"\0"
            + u32(self.bits)
            + u32(count)
            + bytes(2)
            + tag("Bitcoin block hash PoW XOR key", bytes(16))
        )
        self.rhs = self.aux.commitments[self.exp] if self.aux else bytes(32)
        self.hook = tag(
            "Merge-mining hook", tag("Bitcoin block header 1", payload) + bytes(32) + self.rhs
        )
        self.hidden = (
            bytes(6) + tag("Bitcoin prevblock header, hashed", self.prev[::-1])[6:]
        )

    def proof(self, extra, clock, nonce):
        check((len(extra), len(clock), len(nonce)) == (12, 8, 8))
        first = blake2b(
            bytes(4) + self.hook + bytes(4) + extra, digest_size=32
        ).digest()
        result = blake2b(self.hidden + nonce + clock + first, digest_size=32).digest()
        header = (
            self.base
            + u32(self.bits)
            + nonce
            + clock[4:]
            + bytes(4)
            + extra
            + clock[:4]
            + pack("<H", len(self.txs) + 1)
            + bytes(18)
            + u32(self.t["height"])
            + self.rhs
        )
        return int.from_bytes(result, "big"), header

    def block(self, header):
        return block_bytes(
            header, self.coinbase, self.txs, self.t.get("default_witness_commitment")
        )

    def notify(self, clean):
        limit = getattr(self, "local_target", 1 << (224 - self.exp)) - 1
        size = (limit.bit_length() + 7) // 8
        word = limit >> (8 * (size - 3))
        if word & 0x800000:
            size, word = size + 1, word >> 8
        return [
            str(self.index),
            self.hidden.hex(),
            "000000" + self.hook.hex(),
            "",
            [],
            "",
            f"{size:02x}{word:06x}",
            "0" * 16,
            clean,
        ]

    def share(self, username, extra, clock, nonce, block):
        t = self.t
        head = (
            bytes([39, self.index, 1, 8 | int(block), self.exp])
            + clock[:4]
            + nonce[:4]
            + u32(self.version)
        )
        meta = pack(
            "<HIBIQIIIIB",
            self.at,
            self.bits,
            self.split_id,
            t["height"],
            t["coinbasevalue"],
            len(self.txs),
            sum(tx.get("weight", 0) for tx in t["transactions"]),
            sum(map(len, self.txs)),
            sum(tx.get("sigops", 0) for tx in t["transactions"]),
            len(self.path),
        )
        return (
            head
            + counted(extra)
            + username.encode("ascii")
            + bytes(5)
            + b"\3\1"
            + clock
            + nonce
            + b"\4"
            + u32(t["curtime"])
            + b"\1"
            + self.prev
            + meta
            + b"".join(self.path)
            + pack("<BBHH", 2, 1, len(self.b1), len(self.b2))
            + self.b1
            + self.b2
            + (b"\x04" + self.rhs if self.aux else b"")
            + b"\xfe"
        )


def validation(data, jobs, key):
    from nacl.bindings import crypto_shorthash_siphash24

    reader = Cursor(data)
    check(reader.number() == 80)
    kind, idx = reader.number(), reader.number()
    prefix = bytes([80, kind | 128, idx])
    job = jobs.get(idx)
    if kind == 20:
        return prefix + b"\xf7" + reader.take(32) + bytes(4) + b"\xfe"
    if not job:
        return prefix + b"\xf1"
    if kind == 16:
        result = prefix + b"\1" + pack("<H", len(job.txs))
        if not job.txs:
            return result
        checksum = int(
            "a34fc19c5e8876120a793ef16c9354afb81de85a20c794386fa102d94a7bf011", 16
        )
        ids = bytearray()
        for tx in job.txs:
            h = digest(tx)
            checksum ^= int.from_bytes(h, "big")
            ids.extend(crypto_shorthash_siphash24(h, key)[:6])
        return result + ids + checksum.to_bytes(32, "big") + b"\xfe"
    check(kind in (17, 18))
    records = job.txs
    if kind == 17:
        n = reader.number(2)
        check(0 < n <= len(records))
        indexes = [reader.number(2) for _ in range(n)]
        check(len(set(indexes)) == n and max(indexes) < len(records))
        records = [records[i] for i in indexes]
    return (
        prefix
        + b"\1"
        + pack("<H", len(records))
        + b"".join(len(x).to_bytes(3, "little") + x for x in records)
        + b"\xfe"
    )


# FalconLink extensions are negotiated by chain. They are not DATUM v1 for XBT.
PROFILES = {
    "bc3": "BC3Hash",
    "btc": "SHA-256d",
    "bch": "SHA-256d",
    "bch2": "SHA-256d",
    "dgb": "SHA-256d",
    "fb": "SHA-256d",
    "frio": "SHA-256d",
    "xro": "SHA-256d",
    "fjar": "SHA3-256T",
    "xbt": "BLAKE2b",
    "xbtc": "BLAKE2b",
    "esf": "BLAKE2b",
}


CHECKPOINTS = {
    "btc": "00000000000000000002a7c4c1e48d76c5a37902165a270156b7a8d72728a054",
    "bch": "000000000000000001012aaf4b6aa033ddda9d9bbf832b7be597705be5635311",
    "fb": "7b97aef016932a1d983abe3873948411074c4daff894c79e5131eee3bbea9944",
}


def validate_algorithm(coin, template):
    if coin == "bc3":
        check(template["version"] & 0x800)
    if coin == "dgb":
        check(
            template["pow_algo"] == "sha256d" and template["version"] & 0xF00 == 0x200
        )
    if coin == "esf":
        check(template["height"] >= 54500)
        return  # ESF activates BLAKE2b by height without a GBT rule flag.
    check(("!blake2b" in template.get("rules", [])) == (PROFILES[coin] == "BLAKE2b"))


def rules(coin):
    if coin in ("bch", "bch2"):
        return []
    if coin == "dgb":
        return ["segwit", "digidollar-oracle"]
    return ["segwit", "blake2b"] if PROFILES[coin] == "BLAKE2b" else ["segwit"]


def wire_scale(coin):
    # BC3 uses integer ten-thousandths of a Stratum unit on the pool link.
    return 10000 if coin == "bc3" else 1


def wire_unit(coin):
    return share_unit(coin) * wire_scale(coin)


def share_unit(coin):
    # FJAR SV1 miners use 0x1d00ffff, not the old 0x1f0fffff pool override.
    return (1 << 224) if PROFILES[coin] == "BLAKE2b" else 0xFFFF << 208


class ClassicJob(Job):
    """Bitcoin-family SV1 notify, with a per-miner coinbase extranonce."""

    def __init__(self, t, cfg, allocation, index, coin, ticket=b""):
        check(PROFILES[coin] in ("SHA-256d", "SHA3-256T", "BC3Hash"))
        super().__init__(t, cfg, allocation, index, ticket=ticket)
        self.coin = coin
        self.version = t["version"]
        self.b1 = self.coinbase[: len(self.b1)]

    def with_exponent(self, exp):
        variant = super().with_exponent(exp)
        if variant is not self:
            # SV1 hashes b1 + extranonce + b2, not the placeholder coinbase.
            variant.b1 = variant.coinbase[:len(variant.b1)]
        return variant

    def notify(self, clean):
        prev = b"".join(self.prev[i : i + 4][::-1] for i in range(0, 32, 4))
        return [
            str(self.index),
            prev.hex(),
            self.b1.hex(),
            self.b2.hex(),
            [x.hex() for x in self.path],
            f"{self.version:08x}",
            self.t["bits"],
            f"{self.t['curtime']:08x}",
            clean,
        ]

    def proof(self, extra, clock, nonce):
        from hashlib import sha3_256

        check(len(extra) == 12 and len(clock) == 4 and len(nonce) == 4)
        root = digest(self.b1 + extra + self.b2)
        for branch in self.path:
            root = digest(root + branch)
        header = u32(self.version) + self.prev + root + clock + u32(self.bits) + nonce
        if PROFILES[self.coin] == "SHA-256d":
            h = digest(header)
        elif self.coin == "bc3":
            from .bc3 import digest as bc3_digest
            h = bc3_digest(header)
        else:
            h = header
            for _ in range(3):
                h = sha3_256(h).digest()
        return int.from_bytes(h, "little"), header

    def block(self, header, extra=bytes(12)):
        return block_bytes(
            header,
            self.b1 + extra + self.b2,
            self.txs,
            self.t.get("default_witness_commitment"),
            coin=self.coin,
        )

    def share(self, username, extra, clock, nonce, block):
        # Native 0x61 includes the same branch and coinbase sections as XBT,
        # without the Siacoin-specific proof fields.
        data = super().share(username, extra, clock, nonce, block)
        start = 18 + len(extra) + len(username) + 5
        return (
            b"\x61"
            + data[1:3]
            + bytes([int(block)])
            + data[4:start]
            + data[start + 15 :]
        )


BITCOIN_GENESIS = "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f"
GENESIS = {
    "bc3": "000000000c226a41e70717f6d4fbdcb6bfb4fdc40831ccc87fa9cfdd2c57bff6",
    "xbt": BITCOIN_GENESIS,
    "btc": BITCOIN_GENESIS,
    "bch": BITCOIN_GENESIS,
    "fb": BITCOIN_GENESIS,
    "bch2": "0000000028f062b221c1a8a5cf0244b1627315f7aa5b775b931cfec46dc17ceb",
    "dgb": "7497ea1b465eb39f1c8f507bc877078fe016d6fcb6dfad3a64c98dcc6e1e8496",
    "frio": "00000000908e647ce8296582a2d24023ef96a5e7d2320a5815b603463993676d",
    "xro": "00000dd485e4a9e90c3a36fadc7fbb0ff953f8c8d72e34d1fd00850cad2d17d6",
    "fjar": "00000000e7b81419d4934b9f9bad6aa432b3eb853b70c8db1f36addb6605ddac",
    "xbtc": "00000ff9aecbde095b1baaae5f725db579251deb1e83f30c1aa5c5afd0cd6815",
    "esf": "000009975e72bc3c40def7d28fefc84195c30b44f84132d165e38983ea8a3fa6",
}
