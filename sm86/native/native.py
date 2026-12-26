"""The C translator (sm86/native) called from Python: one program's bytes in, its GLSL and reflection out.

Usage: Translator(library).translate(code, control, stage, constants, primitive_header)
"""

import ctypes
import json
from pathlib import Path

SPECIALIZE, DRIVER = 1, 2  # translate.h SM86_TRANSLATE_*


class Unsupported(Exception):
    """What the translator could not do, as glsl.Unsupported."""


class _Input(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_char_p),
        ("code_size", ctypes.c_size_t),
        ("control", ctypes.c_char_p),
        ("control_size", ctypes.c_size_t),
        ("constants", ctypes.c_char_p),
        ("constants_size", ctypes.c_size_t),
        ("primitive_header", ctypes.c_char_p),
        ("primitive_header_size", ctypes.c_size_t),
        ("stage", ctypes.c_char_p),
        ("flags", ctypes.c_uint),
    ]


class _Output(ctypes.Structure):
    _fields_ = [
        ("glsl", ctypes.c_void_p),
        ("reflection", ctypes.c_void_p),
        ("compute_glsl", ctypes.c_void_p),
        ("error", ctypes.c_void_p),
        ("arena_bytes", ctypes.c_size_t),
    ]


def _text(p: int | None) -> str | None:
    return ctypes.string_at(p).decode() if p else None


class Translator:
    def __init__(self, library: Path) -> None:
        self.lib = ctypes.CDLL(str(library))
        self.lib.sm86_translate.argtypes = [ctypes.POINTER(_Input), ctypes.POINTER(_Output)]
        self.lib.sm86_translate.restype = ctypes.c_int
        self.lib.sm86_output_free.argtypes = [ctypes.POINTER(_Output)]
        self.lib.sm86_output_free.restype = None

    def translate(
        self, code: bytes, control: bytes, stage: str, constants: bytes = b"", primitive_header: bytes = b"",
        specialize: bool = False,
    ) -> tuple[str, dict, str | None]:
        """(GLSL, reflection as translate.py writes it, the GLSL of a task or mesh program's compute form)."""
        given = _Input(code, len(code), control, len(control), constants, len(constants), primitive_header,
                       len(primitive_header), stage.encode(), DRIVER | (SPECIALIZE if specialize else 0))  # fmt: skip
        out = _Output()
        try:
            if not self.lib.sm86_translate(ctypes.byref(given), ctypes.byref(out)):
                raise Unsupported(_text(out.error) or "out of memory")
            return _text(out.glsl) or "", json.loads(_text(out.reflection) or "{}"), _text(out.compute_glsl)
        finally:
            self.lib.sm86_output_free(ctypes.byref(out))
