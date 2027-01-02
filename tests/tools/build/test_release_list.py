"""Each package has its list beside it (tools/build/release.py update_list), which the start screen's update needs to
download only what changed: made by the recomp-update of this machine, whatever system the package is for, and of the
version the packages carry.

Usage: uv run pytest tests/tools/build/test_release_list.py
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
import dist  # noqa: E402
import release  # noqa: E402


@pytest.mark.skipif(os.name == "nt", reason="the tool of the test is a shell script")
@pytest.mark.parametrize(("machine", "pin"), [("x86_64", "linux"), ("aarch64", "linux-aarch64")])
def test_list_beside_the_package(tmp_path, monkeypatch, machine, pin):
    tool = tmp_path / "recomp-update"
    tool.write_text('#!/bin/sh\necho "$1 $2 $(basename "$3") $4" > "$5"\n')
    asked = []
    monkeypatch.setattr(release.platform, "machine", lambda: machine)
    monkeypatch.setattr(dist, "fetch", lambda *a: asked.append(a) or tool)
    package = tmp_path / "mkw-recomp-9.9.9-windows-x64.zip"
    package.write_bytes(b"")
    out = release.update_list(package)
    assert out == tmp_path / "mkw-recomp-9.9.9-windows-x64.zip.files"
    assert out.read_text() == "list --package mkw-recomp-9.9.9-windows-x64.zip --out\n"
    url, want = dist.PINS[pin]["recomp-update"]
    assert asked == [(url, want, url.split("/download/")[1])]


def test_each_recomp_update_in_a_folder_of_its_version(monkeypatch):
    # their files have the same name in every version: one left by the version before failed the sha256 check
    monkeypatch.setattr(dist, "fetch", lambda _url, _want, name: name)
    version = dist.UPDATE.rstrip("/").rsplit("/", 1)[1]
    assert dist.fetch_pin(dist.UPDATE + "recomp-update.exe", "aa") == f"{version}/recomp-update.exe"
    assert dist.fetch_pin("https://ziglang.org/download/1/zig.zip", "aa") == ""


def test_every_package_goes_up_with_its_list():
    flow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    paths = [line.split("path:")[1].strip() for line in flow.splitlines() if "path: build/release/" in line]
    assert paths == ["build/release/*.AppImage*", "build/release/*.AppImage*", "build/release/*.zip*"]
