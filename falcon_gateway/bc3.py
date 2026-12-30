# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
"""Use the upstream BitcoinIII-Core BC3Hash implementation, only for BC3."""
import ctypes
from functools import lru_cache
import os
from pathlib import Path
import sys


def _run(function, header):
    if len(header) != 80:
        raise ValueError('BitcoinIII headers must be 80 bytes')
    result = (ctypes.c_ubyte * 32)()
    if function(bytes(header), result):
        raise ValueError('BC3Hash failed')
    return bytes(result)


@lru_cache(maxsize=1)
def load():
    path = Path(os.getenv('FALCONLINK_BC3_LIBRARY') or Path(sys.prefix)/'lib/libbc3.so')
    if not path.is_absolute():
        raise ValueError('Use an absolute path to libbc3')
    try:
        function = ctypes.CDLL(str(path)).bc3_header
    except (OSError, AttributeError) as exc:
        raise ValueError('Build the BitcoinIII library with native/build-bc3.sh') from exc
    function.argtypes = (ctypes.c_char_p, ctypes.POINTER(ctypes.c_ubyte))
    function.restype = ctypes.c_int
    header = bytes.fromhex('00080020') + bytes(range(64)) + bytes.fromhex('00d2496bffff7f202a000000')
    if _run(function, header).hex() != 'eef9a6934aa1719f19bdea11824927d4cd58b0995033b99edb4bf2370d77160e':
        raise ValueError('Unexpected BitcoinIII library result')
    return function


def digest(header):
    return _run(load(), header)
