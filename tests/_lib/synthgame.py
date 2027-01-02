"""A game of our own for the setup's tests: a small AArch64 program written here by hand, as an NSO in an exefs/ beside a
romfs/, that prepare.py takes for a dump of Mario Kart World once versions.py names its build id.

Why: the whole setup (copy, generate, compile, link, the shader step, cleanup) only ran with a dump, on a maintainer's PC
before a release; the CI and a contributor saw its steps one by one. Nothing here comes from the game: no word, address
or file of it. The idea is Longshot's synthetic-game crate (GPL-3.0; none of its code).

The program covers what a break of the lifter, the glue or the link shows in: integer and floating-point arithmetic,
vectors, memory with write-back, flags, calls through a table the relocations fill, a system call, and a function large
enough for a chunk of its own. main(n) mixes each part's result into one number, which result() computes here.

Usage: import synthgame
       exefs = synthgame.write(tmp_path / "dump")     # exefs/ and romfs/ inside; needs a clang with the AArch64 target
       synthgame.result(n)                            # what the lifted program returns for n
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import struct
import subprocess

BUILD_ID = "5159a7e71c000001"  # the first 8 bytes, as recomp/versions.py keys a version
RODATA, DATA, TABLE, DYNAMIC, BSS = 0x10000, 0x11000, 0x11000, 0x11100, 0x12000  # module offsets
EH_FRAME_HDR = RODATA + 0x10
SVC = 0x55
BIG = 9000  # instructions of `big`: past gen.py's --big-fn (300 000 estimated bytes of C), a chunk of its own

ASM = f"""
    .text
start:
    .word 0, mod0 - start
mod0:
    .ascii "MOD0"
    .word {DYNAMIC:#x} - (mod0 - start), {BSS:#x} - (mod0 - start), {BSS:#x} + 0x1000 - (mod0 - start)
    .word {EH_FRAME_HDR:#x} - (mod0 - start), {EH_FRAME_HDR:#x} + 0x80 - (mod0 - start), 0
    .balign 16

main:                               // x0 = n
    stp x29, x30, [sp, #-48]!
    mov x29, sp
    stp x19, x20, [sp, #16]
    stp x21, x22, [sp, #32]
    mov x19, x0
    adr x20, start + {TABLE:#x}
    mov x21, #0
    mov w22, #5                     // the parts of the table
1:  ldr x8, [x20], #8
    mov x0, x19
    blr x8
    eor x21, x0, x21, ror #13
    subs w22, w22, #1
    b.ne 1b
    add x0, x21, x19
    svc #{SVC:#x}
    ldp x21, x22, [sp, #32]
    ldp x19, x20, [sp, #16]
    ldp x29, x30, [sp], #48
    ret
    .balign 16

integers:                           // a 32-bit hash, a division and its remainder
    mov w1, #0x9dc5
    movk w1, #0x811c, lsl #16
    mov w2, #0x193
    movk w2, #0x100, lsl #16
    mov w3, #1
1:  eor w1, w1, w3
    mul w1, w1, w2
    ror w1, w1, #7
    add w3, w3, #1
    cmp w3, w0
    b.ls 1b
    mov w4, #1009
    udiv w5, w1, w4
    msub w6, w5, w4, w1
    tst w6, #1
    csinc w6, w6, w6, ne
    orr x0, x6, x5, lsl #32
    ret
    .balign 16

floats:                             // floor(sqrt(n / 2 + 0.5) * 65536), by way of single precision for its last term
    scvtf d0, x0
    fmov d1, #0.5
    fmul d0, d0, d1
    fcvt s2, d1
    fcvt d2, s2
    fadd d0, d0, d2
    fsqrt d0, d0
    fcvtzs x0, d0, #16
    ret
    .balign 16

memory:                             // 16 words of .bss written with write-back, read back in pairs
    adr x1, start + {BSS:#x}
    mov x2, x1
    mov w3, #0
1:  madd w4, w3, w3, w0
    str w4, [x2], #4
    add w3, w3, #1
    cmp w3, #16
    b.lo 1b
    mov w0, #0
2:  ldp w4, w5, [x1], #8
    add w0, w0, w4
    eor w0, w0, w5
    cmp x1, x2
    b.lo 2b
    ret
    .balign 16

vectors:                            // (n, n + 1, n + 2, n + 3) squared and added
    adr x1, start + {RODATA:#x}
    dup v0.4s, w0
    ldr q1, [x1]
    add v0.4s, v0.4s, v1.4s
    mul v0.4s, v0.4s, v0.4s
    addv s0, v0.4s
    fmov w0, s0
    ret
    .balign 16

big:
    .rept {BIG}
    add x0, x0, #3
    .endr
    ret
"""
FUNCTIONS = ("integers", "floats", "memory", "vectors", "big")  # the table's, in order
M32, M64 = 0xFFFFFFFF, (1 << 64) - 1


def _ror(v: int, n: int, bits: int) -> int:
    return (v >> n | v << (bits - n)) & ((1 << bits) - 1)


def _parts(n: int) -> dict[str, int]:
    h = 0x811C9DC5
    for i in range(1, max(n, 1) + 1):
        h = _ror((h ^ i) * 0x1000193 & M32, 7, 32)
    q, r = divmod(h, 1009)
    words = [(i * i + n) & M32 for i in range(16)]
    acc = 0
    for a, b in zip(words[::2], words[1::2], strict=True):
        acc = (acc + a & M32) ^ b
    lanes = sum((n + i) ** 2 for i in range(4)) & M32
    return {"integers": q << 32 | (r if r & 1 else r + 1), "floats": math.floor(math.sqrt(n * 0.5 + 0.5) * 65536),
            "memory": acc, "vectors": lanes, "big": n + 3 * BIG}  # fmt: skip


def svc(x: int) -> int:
    """What the test's host answers the program's system call."""
    return x * 3 + 1 & M64


def result(n: int, **changed: int) -> int:
    """main(n), computed here; changed: what a part returns instead (a mod's doing)."""
    acc, parts = 0, _parts(n) | changed
    for name in FUNCTIONS:
        acc = parts[name] ^ _ror(acc, 13, 64)
    return svc(acc + n & M64)


def clang() -> str | None:
    """A clang with the AArch64 target (the distributions' have every target, Apple's and some vendors' only their own)."""
    cc = shutil.which("clang")
    if not cc:
        return None
    targets = subprocess.run([cc, "--print-targets"], capture_output=True, text=True, timeout=60)
    return cc if "aarch64 " in targets.stdout else None


def _assemble(cc: str, work: Path) -> tuple[bytes, dict[str, int]]:
    """.text and the offset of each label, read from the object: no linker, since nothing in it needs a relocation."""
    (work / "game.s").write_text(ASM)
    subprocess.run([cc, "--target=aarch64-none-elf", "-c", str(work / "game.s"), "-o", str(work / "game.o")], check=True)
    o = (work / "game.o").read_bytes()
    shoff, (shentsize, shnum, shstrndx) = struct.unpack_from("<Q", o, 0x28)[0], struct.unpack_from("<3H", o, 0x3A)
    sections = [struct.unpack_from("<IIQQQQIIQQ", o, shoff + i * shentsize) for i in range(shnum)]
    body = lambda s: o[s[4] : s[4] + s[5]]  # noqa: E731
    cstr = lambda table, at: table[at : table.index(b"\0", at)].decode()  # noqa: E731
    named = {cstr(body(sections[shstrndx]), s[0]): s for s in sections}
    assert ".rela.text" not in named, "the program must not need a linker"
    symtab, strtab = body(named[".symtab"]), body(named[".strtab"])
    labels = {}
    for at in range(0, len(symtab), 24):
        name, _info, _other, _shndx, value = struct.unpack_from("<IBBHQ", symtab, at)
        labels[cstr(strtab, name)] = value
    return body(named[".text"]), labels


def nso(cc: str, work: Path) -> tuple[bytes, dict[str, int]]:
    """exefs/main and its labels' module offsets. The segments are stored as they are (flags 0)."""
    text, labels = _assemble(cc, work)
    assert len(text) <= RODATA
    entries = sorted(labels[name] for name in ("main", *FUNCTIONS))
    # .eh_frame_hdr: version 1, sdata4 pcrel, udata4, sdata4 datarel; then its search table, (function, FDE) from itself
    hdr = struct.pack("<4B", 1, 0x1B, 0x03, 0x3B) + struct.pack("<iI", 0, len(entries))
    hdr += b"".join(struct.pack("<ii", at - EH_FRAME_HDR, 0) for at in entries)
    rodata = struct.pack("<4I", 0, 1, 2, 3) + hdr
    relocs = [(TABLE + 8 * i, labels[name]) for i, name in enumerate(FUNCTIONS)]
    relocs.append((TABLE + 8 * len(FUNCTIONS), labels["main"]))
    rela_at = DYNAMIC + 0x40
    dynamic = struct.pack("<6Q", 7, rela_at, 8, 24 * len(relocs), 0, 0)  # DT_RELA, DT_RELASZ, DT_NULL
    data = bytearray(0x1000)
    data[DYNAMIC - DATA : DYNAMIC - DATA + len(dynamic)] = dynamic
    for i, (where, target) in enumerate(relocs):
        struct.pack_into("<QQQ", data, rela_at - DATA + 24 * i, where, 1027, target)  # R_AARCH64_RELATIVE
    head, at = bytearray(0x100), 0x100
    head[:4] = b"NSO0"
    for i, (off, seg) in enumerate(((0, text), (RODATA, rodata), (DATA, bytes(data)))):
        struct.pack_into("<III", head, 0x10 + 0x10 * i, at, off, len(seg))
        struct.pack_into("<I", head, 0x60 + 4 * i, len(seg))
        at += len(seg)
    struct.pack_into("<I", head, 0x3C, 0x1000)  # .bss
    head[0x40:0x48] = bytes.fromhex(BUILD_ID)
    return bytes(head) + text + rodata + bytes(data), labels


def write(top: Path, cc: str) -> dict[str, int]:
    """A dump of the program in top: exefs/main and a romfs/ of two files. Returns main's labels."""
    (top / "exefs").mkdir(parents=True)
    (top / "romfs/Data").mkdir(parents=True)
    (top / "romfs/Data/a.bin").write_bytes(bytes(range(256)) * 16)
    (top / "romfs/Data/b c.txt").write_text("a name with a space\n")
    work = top.parent / f"{top.name}-asm"
    work.mkdir()
    main, labels = nso(cc, work)
    (top / "exefs/main").write_bytes(main)
    return labels


def know_version(src: Path) -> None:
    """The package's copy of the sources (dist.copy_sources) told of this game: a version and its empty patch table, and
    without the added languages, which are made from the game's own fonts and texts."""
    versions = src / "recomp/versions.py"
    text, last = versions.read_text(encoding="utf-8"), "VERSIONS = (\n"
    assert text.count(last) == 1
    row = f'    Version("0.0.1", 1, "{BUILD_ID}", 2, ROOT / "recomp/patches-synth.txt"),\n'
    versions.write_text(text.replace(last, last + row), encoding="utf-8")
    (src / "recomp/patches-synth.txt").write_text("# the synthetic game has no patches\n")
    for translation in (src / "i18n/game/base").glob("*.tsv"):
        translation.unlink()
