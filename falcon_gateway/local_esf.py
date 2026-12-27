"""aux2: local ESF transaction selection with a pool-assigned rolling split.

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
