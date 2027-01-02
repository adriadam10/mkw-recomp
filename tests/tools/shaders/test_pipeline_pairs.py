"""tools/shaders/pipeline_pairs.py takes each program's key from index.csv: reading the two files of every program again
took 110 to 520 s in the setups of players on Windows (02/01/2027). An index.csv without the column (a setup-work left
by an older version) still gives the same list.

Usage: uv run pytest tests/tools/shaders/test_pipeline_pairs.py
"""

from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/shaders"))
import pipeline_pairs

STAGES = {"v": "vs", "f": "ps", "alone": "ps", "c": "cs"}


def extracted(folder: Path, with_key: bool) -> Path:
    folder.mkdir()
    with (folder / "index.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sha1", "stage", "code_bytes", "source", "program", *(["key"] if with_key else [])])
        for sha, stage in STAGES.items():
            (folder / f"{sha}.ctl").write_bytes(b"ctl " + sha.encode())
            (folder / f"{sha}.code").write_bytes(b"code " + sha.encode())
            key = hashlib.sha256(b"ctl " + sha.encode() + b"code " + sha.encode()).hexdigest()
            w.writerow([sha, stage, 4, "romfs/Shader/a", 0, *([key] if with_key else [])])
    (folder / "pairs.csv").write_text("vs,ps\nv,f\n")
    return folder


def test_the_index_key_gives_the_same_list_without_the_files(tmp_path: Path) -> None:
    old, new = extracted(tmp_path / "old", False), extracted(tmp_path / "new", True)
    assert pipeline_pairs.write(old, tmp_path / "old.bin") == 3
    for p in [*new.glob("*.ctl"), *new.glob("*.code")]:
        p.unlink()
    assert pipeline_pairs.write(new, tmp_path / "new.bin") == 3
    assert (tmp_path / "new.bin").read_bytes() == (tmp_path / "old.bin").read_bytes()


def test_without_the_column_the_files_are_needed(tmp_path: Path) -> None:
    old = extracted(tmp_path / "old", False)
    (old / "v.ctl").unlink()
    with pytest.raises(FileNotFoundError):
        pipeline_pairs.write(old, tmp_path / "old.bin")
