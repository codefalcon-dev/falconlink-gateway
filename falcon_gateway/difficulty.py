# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Local SV1 targets are independent of the negotiated pool exponent."""
import re
from decimal import Decimal

MINIMUM = Decimal('0.0001')
MAXIMUM = 2**52


def parse(value):
    raw = str(value).strip()
    if not re.fullmatch(r'[0-9]{1,16}(?:\.[0-9]{1,4})?', raw):
        raise ValueError("Use difficulty 0.0001 to 2^52, up to four decimal places")
    n = Decimal(raw)
    if not MINIMUM <= n <= MAXIMUM:
        raise ValueError("Difficulty out of range")
    if n == int(n):
        return int(n)
    if Decimal(str(float(n))) != n:
        raise ValueError("Difficulty loses precision")
    return float(n)


def settings(coin, config):
    initial = parse(config.get('difficulty', 0.0008 if coin == 'bc3' else 1 if coin == 'fjar' else 2048))
    floor = parse(config.get('minimum_difficulty', 0.0001 if coin in ('fjar', 'bc3') else min(initial, 2048)))
    if floor > initial:
        raise ValueError("Minimum difficulty exceeds initial difficulty")
    return initial, floor


def fixed_request(password):
    # Do not retain or forward passwords. Only accept a complete d= token.
    tokens = re.split(r'[,;|\s]+', password) if isinstance(password, str) else []
    values = [part[2:] for part in tokens if part.lower().startswith('d=')]
    if len(values) > 1:
        raise ValueError("Multiple difficulty requests")
    return parse(values[0]) if values else None


def threshold(unit, difficulty):
    numerator, denominator = Decimal(str(difficulty)).as_integer_ratio()
    return unit * denominator // numerator
