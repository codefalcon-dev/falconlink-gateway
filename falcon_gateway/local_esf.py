# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""aux2: local ESF transaction selection with a pool-assigned payout split.

Only consensus fields and transactions cross the link. The two sides build
the same child independently. No node URLs or credentials are serialized.
"""
from struct import pack

from .wire import check
from .work import Cursor, Job, counted, rules, tag, validate_algorithm


def offer(t):
    validate_algorithm("esf", t)
    txs = t["transactions"]
    check(len(txs) < 65535)
    header = pack("<32sIIIQH", bytes.fromhex(t["previousblockhash"]), t["height"],
                  t["version"], t["curtime"], t["coinbasevalue"], len(txs))
    witness = bytes.fromhex(t.get("default_witness_commitment", ""))
    body = bytearray(b"\x6a" + header + counted(witness))
    for tx in txs:
        raw = bytes.fromhex(tx["data"])
        body.extend(bytes.fromhex(tx["txid"]) + len(raw).to_bytes(3, "little") + raw)
    check(len(body) < (1 << 22) - 16)
    return bytes(body)


def read_offer(packet, tip):
    r = Cursor(packet)
    check(r.number() == 106 and r.take(32).hex() == tip["previousblockhash"])
    check(r.number(4) == tip["height"] and r.number(4) == tip["version"])
    clock, value, count, witness = r.number(4), r.number(8), r.number(2), r.field()
    subsidy = tip["coinbasevalue"] - sum(tx["fee"] for tx in tip["transactions"])
    check(max(1, subsidy) <= value <= 21000000 * 100000000)
    check(clock >= tip["mintime"] and count < 65535)
    check(len(witness) == 38 and witness.startswith(bytes.fromhex("6a24aa21a9ed")))
    txs = []
    for _ in range(count):
        txid, size = r.take(32), r.number(3)
        check(size >= 60)
        txs.append(dict(txid=txid.hex(), data=r.take(size).hex()))
    check(not r.data)
    return dict(tip, curtime=clock, coinbasevalue=value, transactions=txs,
                default_witness_commitment=witness.hex())


def assignment(ticket, commitment, outputs):
    return b"\x6b" + ticket + commitment + b"".join(pack("<Q", n) + counted(s) for n, s in outputs)


def read_assignment(packet, value):
    r = Cursor(packet)
    check(r.number() == 107)
    ticket, expected, outputs = r.take(32), r.take(32), []
    while r.data:
        amount, script = r.number(8), r.field()
        check(amount and 2 <= len(script) <= 80 and len(outputs) < 512)
        outputs.append((amount, script))
    check(outputs and sum(n for n, _ in outputs) == value - value // 100)
    return ticket, expected, outputs


def child(t, config, outputs, ticket):
    return Job(dict(t, version=t["version"] | 256), config, (1, outputs), 1,
               ticket=ticket, salt=ticket[:4])


def variant(base, exponent):
    job = base.with_exponent(exponent)
    score, header = job.proof(bytes(12), bytes(8), bytes(8))
    return tag("1175/aux/commitment", score.to_bytes(32, "little")), header, job


def proposal(base):
    # ESF checks the parent's actual PoW even in proposal mode. Validate the
    # same Merkle root, payments and transactions as a standalone candidate.
    _, header = base.proof(bytes(12), bytes(8), bytes(8))
    header = pack("<I", base.version & ~256) + header[4:]
    return dict(mode="proposal", rules=rules("esf"), data=base.block(header).hex())


def payout_address(script_hex):
    """Display standard ESF mainnet outputs even on template-only RPC accounts."""
    from hashlib import sha256

    script = bytes.fromhex(script_hex)
    if len(script) == 25 and script.startswith(b"\x76\xa9\x14") and script.endswith(b"\x88\xac"):
        payload = bytes([51]) + script[3:-2]
    elif len(script) == 23 and script.startswith(b"\xa9\x14") and script.endswith(b"\x87"):
        payload = bytes([50]) + script[2:-1]
    else:
        if not 4 <= len(script) <= 42 or script[1] != len(script) - 2:
            return None
        version = script[0] - 80 if script[0] else 0
        if not (script[0] == 0 and script[1] in (20, 32) or 1 <= version <= 16):
            return None
        # Witness v0 uses Bech32; v1+ uses Bech32m.
        alphabet = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
        bits = "".join(f"{byte:08b}" for byte in script[2:])
        data = [version] + [int(bits[i:i+5].ljust(5, "0"), 2) for i in range(0, len(bits), 5)]
        hrp = b"esf"
        expanded = [c >> 5 for c in hrp] + [0] + [c & 31 for c in hrp]
        checksum = 1
        for value in expanded + data + [0] * 6:
            top = checksum >> 25
            checksum = ((checksum & 0x1ffffff) << 5) ^ value
            for i, generator in enumerate((0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)):
                if top & (1 << i):
                    checksum ^= generator
        checksum ^= 0x2bc830a3 if version else 1
        data.extend((checksum >> shift) & 31 for shift in range(25, -1, -5))
        return "esf1" + "".join(alphabet[v] for v in data)

    value = int.from_bytes(payload + sha256(sha256(payload).digest()).digest()[:4], "big")
    result = ""
    while value:
        value, index = divmod(value, 58)
        result = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"[index] + result
    return result
