"""ARM64 words written by hand, for the model modules the tools of tools/analisis are tested on.

Usage: from arm64 import RET, bl, ldr_x
"""

from __future__ import annotations

RET, NOP = 0xD65F03C0, 0xD503201F


def ldr_x(t: int, n: int, off: int) -> int:
    return 0xF9400000 | (off // 8) << 10 | n << 5 | t


def ldr_w(t: int, n: int, off: int) -> int:
    return 0xB9400000 | (off // 4) << 10 | n << 5 | t


def ldr_s(t: int, n: int, off: int) -> int:
    return 0xBD400000 | (off // 4) << 10 | n << 5 | t


def mov(d: int, m: int) -> int:
    return 0xAA0003E0 | m << 16 | d


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


def blr(n: int) -> int:
    return 0xD63F0000 | n << 5
