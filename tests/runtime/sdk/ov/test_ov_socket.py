"""The log of LAN play says who answers (lan_heard and lan_called of runtime/sdk/ov/ov_socket.c, cut out of the source):
each other PC once, never this one's own broadcast coming back; 20 s of calling without any is one line, not one per
datagram, and another lobby opened later can say it again; once a PC was heard it is never said.

Usage: uv run pytest tests/runtime/sdk/ov/test_ov_socket.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/sdk/ov/ov_socket.c"

HARNESS = r"""
#include <arpa/inet.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { ++*m; }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static void rt_log(const char *f, ...) { va_list a; va_start(a, f); vprintf(f, a); va_end(a); puts(""); }
static uint32_t lan_own;
#include "who.inc"

static uint64_t now = 1000000000ull;
static void call(int seconds) { for (int i = 0; i < seconds * 2; i++) lan_called(now), now += 500000000ull; }

int main(void) {
    lan_own = inet_addr("192.0.2.1");
    call(15), lan_heard(lan_own), lan_heard(inet_addr("127.0.0.1"));
    puts("15 s"), call(60);
    puts("another lobby"), now += 60000000000ull, call(30);
    puts("heard"), lan_heard(inet_addr("192.0.2.40")), lan_heard(inet_addr("192.0.2.40")), lan_heard(inet_addr("192.0.2.41"));
    now += 60000000000ull, call(60);
    return 0;
}
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the harness uses arpa/inet.h")
def test_who_answers(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define LAN_ALONE_NS", "int ov_lan_peer_first(")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"who.inc": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    said = [line.split(" of LAN play")[0] for line in r.stdout.splitlines()]
    alone = "lan: no other PC heard in 20 s"
    assert said == [
        "15 s", alone, "another lobby", alone,
        "heard", "lan: heard another PC, 192.0.2.40", "lan: heard another PC, 192.0.2.41",
    ]  # fmt: skip
