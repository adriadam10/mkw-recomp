"""Load a tool, a module of tools/, recomp/, sm86/... named by its path, as a test's subject.

Why: 46 tests each had the same four lines of importlib (02/01/2027). By path, not by sys.path: two tools may share a
name (layout.py, run.py), and a second test would be given the first one's.

Usage: undo_fix = toolmod.load(ROOT / "tools/tests/undo_fix.py")
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from typing import Any


def load(source: Path, name: str | None = None, at: Path | None = None) -> ModuleType:
    """A new copy of the module at source, its top level run. name: what other modules import it as, when they do. at: its
    place in the repo, when source may be a copy elsewhere (undo_fix.py's) and the tool finds the repo from its own path."""
    name = name or f"{source.stem}_under_test"
    spec = importlib.util.spec_from_file_location(name, source)
    assert spec and spec.loader, source
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass looks its module up there while the class is made
    module.__file__ = str(at or source)
    spec.loader.exec_module(module)
    return module


class SerialPool:
    """In place of a tool's ProcessPoolExecutor: the work in this process, where the test's stand-ins are."""

    def __init__(self, *_a: object, **_k: object) -> None:
        pass

    def __enter__(self) -> SerialPool:
        return self

    def __exit__(self, *_a: object) -> None:
        pass

    def map(self, fn: Callable[[Any], Any], items: Iterable[Any], **_k: object) -> Iterator[Any]:
        return map(fn, items)
