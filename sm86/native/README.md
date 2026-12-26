# sm86/native

The SM86 → GLSL translator of [../translate/](../translate/README.md) in C, for the player's setup: the same text for
every program of the copy at 1/16 of the CPU time (11 561 programs, 787 s against 49 s, 26/12/2026), with a decoder of
its own, so it needs no encoding specification and the setup downloads nothing from NVIDIA. When it cannot be compiled,
the setup uses the Python one.

From [Pit Stop](https://github.com/exploitizm/mkw-pit-stop) (MIT; its ddfbf25a and be4269ee), brought up to this
repository's rules.

**A rule is written and tested in the Python translator first, then here**; both are finished when
`uv run tools/shaders/native_check.py` says that no program differs (~1.5 min, needs the game's shaders and the spec).

| File | What it does |
|---|---|
| `native_build.py` | Compiles the library: `library()` for the setup (kept by a hash of the sources and the compiler), or by hand |
| `native.py` | The library called from Python (`translate.py --native LIB`) |
| `translate.h`, `translate.c` | The interface, memory in and memory out with no global state, and the assembly of the program |
| `decode.h`, `decode.c` | Hand-written decoder: mnemonic, class and fields of the instruction forms the game uses |
| `program.h`, `program.c` | The program with its header and decoded instructions (`frontend/program.py`) |
| `flow.h`, `flow.c`, `flow_sim.c` | Structured control flow and its proof by simulation (`frontend/flow.py`, `flow_sim.py`) |
| `builder.h`, `builder.c` | The program's state and the operands' text (`glsl/core.py`, `common.py`) |
| `alu.c`, `memory.c`, `thread.c`, `texture.c`, `subroutines.c`, `head.c` | The `glsl/` file of the same name (`mem.py`, `tex.py`) |
| `analysis.c` | `glsl/first_store.py` and `glsl/int_hints.py`, their patterns matched by hand |
| `constants.h`, `constants.c` | Generated: the helper texts of `common.py` and `head.py`; `emit_constants.py` writes them again after a change there |
| `support.h`, `support.c` | Memory of one call, strings, errors |
