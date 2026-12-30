// Copyright (c) 2026 CodeFalcon
// SPDX-License-Identifier: MIT
// Thin C ABI around the unmodified BitcoinIII Core consensus implementation.
#include <bc3/bc3.hpp>
#include <cstring>
extern "C" int bc3_header(const unsigned char* header, unsigned char* out) noexcept {
    try {
        const auto digest = bc3::bc3hash(header, 80);
        std::memcpy(out, digest.data(), digest.size());
        return 0;
    } catch (...) {
        return -1;
    }
}
