# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Public miner discovery. No RPC, wallet, worker or authentication fields."""
from . import __version__
from .difficulty import settings
from .work import PROFILES, wire_scale


def catalog():
    from .ui import POOL_PRESETS, SURGE_PORTS, SOLO_PORTS

    profiles = {}
    for coin, name in (("fjar", "FJARCODE"), ("bc3", "BitcoinIII")):
        initial, minimum = settings(coin, {})
        profiles[coin] = {
            "name": name, "ticker": coin.upper(), "algorithm": PROFILES[coin],
            "miner_algorithm": PROFILES[coin].lower(), "merged_mining": False,
            "initial_difficulty": initial, "minimum_difficulty": minimum,
            "pool_difficulty_unit": 1 / wire_scale(coin),
            "pool_host": POOL_PRESETS[coin]["pool_host"],
            "gateway_outbound_tcp": {"tides": POOL_PRESETS[coin]["pool_port"], "surge": SURGE_PORTS[coin], "solo": SOLO_PORTS[coin]},
            "node": "BitcoinIII Core" if coin == "bc3" else "FJARCODE Core",
            "requires_native_bc3hash": coin == "bc3",
        }
    return {
        "schema": 1, "gateway_version": __version__, "profiles": profiles,
        "miner": {"protocol": "SV1", "scheme": "stratum+tcp", "default_port": 3333,
                  "username": "PAYOUT_ADDRESS.worker01", "vardiff": "x", "fixed": "d=<difficulty>"},
    }


def discovery(gateway):
    result = catalog()
    result["active"] = {
        "ticker": gateway.coin.upper(), "algorithm": PROFILES[gateway.coin],
        "payout_mode": gateway.payout_mode,
        "miner_port": gateway.cfg["stratum"]["listen_port"],
        "initial_difficulty": gateway.difficulty,
        "minimum_difficulty": gateway.minimum_difficulty,
        "ready": bool(gateway.pool_config and gateway.jobs.get(gateway.index)
                      and gateway.listener and gateway.listener.is_serving()),
    }
    return result
