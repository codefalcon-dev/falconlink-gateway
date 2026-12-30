#!/usr/bin/env bash
# Copyright (c) 2026 CodeFalcon
# SPDX-License-Identifier: MIT
# Build against the pinned upstream BitcoinIII-Core tree.
set -euo pipefail
src=$(realpath "${1:?pass the path to a clean BitcoinIII-Core checkout}")
test "$(git -C "$src" rev-parse HEAD)" = 9fe5664d28f37bcd37cc20883f78e85b0255269e
test -z "$(git -C "$src" status --porcelain)"
dest=$(realpath -m "${2:-${VIRTUAL_ENV:?activate the FalconLink venv}/lib/libbc3.so}")
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
cmake -S "$src" -B "$build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DENABLE_IPC=OFF \
  -DENABLE_WALLET=OFF -DBUILD_TESTS=OFF -DBUILD_FUZZ_BINARY=OFF
cmake --build "$build" --target bitcoin_bc3 secp256k1 -j2
g++ -std=c++20 -O2 -fPIC -shared -Wl,-z,defs -Wl,--exclude-libs,ALL \
  -I"$src/src/crypto/bc3/include" "$(dirname "$0")/bridge.cpp" \
  "$build/lib/libbitcoin_bc3.a" "$build/src/secp256k1/lib/libsecp256k1.a" -o "$build/libbc3.so"
FALCONLINK_BC3_LIBRARY="$build/libbc3.so" PYTHONPATH="$(dirname "$0")/.." python3 -c 'from falcon_gateway.bc3 import load; load()'
install -D -m755 "$build/libbc3.so" "$dest"
