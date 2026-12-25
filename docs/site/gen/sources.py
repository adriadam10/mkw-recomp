"""Reads what the site shows from the files the project already keeps, so that no number on it is typed twice.

Why: a website written by hand goes stale with the next release. The changelog, the roadmap, the performance tables
and the wiki are maintained anyway; the site is built from them.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import statistics
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

from markdown_it import MarkdownIt

REPO = "https://github.com/adriadam10/mkw-recomp"
WIKI = REPO + "/wiki"
API = "https://api.github.com/repos/adriadam10/mkw-recomp"
ISSUE = re.compile(r"(?<![\w&/#])(discussion )?#(\d{1,5})\b")
# what a wiki entry may not speak of to be shown: getting or preparing game files (the site never does)
GAME_FILES = re.compile(r"\b(dump\w*|decrypt\w*|prod\.keys|title\.keys|exefs|romfs|nsp|nsz|xci|xcz)\b", re.I)
PARTS = ("gpu", "cpu", "ram", "os")  # the groups of performance-recomplauncher.tsv the performance page can show
RECENT = 3   # as many as its "-recent" rows are made of (the maintainers' review tool)
# where a link of the wiki may lead; anyone with a GitHub account may be able to edit a wiki
HOSTS = {"github.com", "discord.gg", "archive.org", "developer.nvidia.com", "gamebanana.com"}

_md = MarkdownIt("commonmark", {"html": False}).enable("table")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"


def _link_issues(html: str) -> str:
    """#123 as a link to the issue, outside existing links and code."""
    out, skip = [], 0
    for part in re.split(r"(<[^>]+>)", html):
        if part.startswith("<"):
            if re.match(r"<(a|code|pre)[\s>]", part):
                skip += 1
            elif re.match(r"</(a|code|pre)>", part):
                skip -= 1
        elif not skip:
            part = ISSUE.sub(
                lambda m: f'{m[1] or ""}<a href="{REPO}/{"discussions" if m[1] else "issues"}/{m[2]}">#{m[2]}</a>', part)
        out.append(part)
    return "".join(out)


def render(text: str, base: str, page: str = "") -> str:
    """Markdown to HTML; a relative link points at `base` (the folder or wiki the text came from, and there `page`).

    Images are left as their text; in wiki text a link to a host that is not in HOSTS keeps only its words.
    """

    def absolute(href: str) -> str:
        if re.match(r"[a-z]+:", href):
            return href
        if base == WIKI:
            return f"{WIKI}/{page}{href}" if href.startswith("#") else f"{WIKI}/{href}"
        return urllib.parse.urljoin(base, href)

    tokens = _md.parse(text)
    for token in tokens:
        dropped = False
        for child in token.children or []:
            if child.type == "link_open":
                target = absolute(str(child.attrGet("href")))
                parts = urllib.parse.urlsplit(target)
                dropped = base == WIKI and (parts.scheme != "https" or parts.hostname not in HOSTS)
                child.attrSet("href", target)
                if dropped:
                    child.type, child.tag, child.nesting = "text", "", 0
            elif child.type == "link_close" and dropped:
                child.type, child.tag, child.nesting, dropped = "text", "", 0, False
            elif child.type == "image":
                child.type, child.tag = "text", ""
    html = _md.renderer.render(tokens, _md.options, {})
    html = html.replace("<table>", '<div class="scroll" tabindex="0"><table>').replace("</table>", "</table></div>")
    return _link_issues(html)


def inline(text: str, base: str) -> str:
    html = render(text, base).strip()
    return html.removeprefix("<p>").removesuffix("</p>")


def changelog(root: Path) -> list[dict]:
    """One entry per `## <version>` section of CHANGELOG.md, newest first as written."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    parts = re.split(r"^## (\d[^\n]*)\n", text, flags=re.M)
    base = REPO + "/blob/main/"
    return [{"version": v.strip(), "html": render(body.strip(), base)} for v, body in zip(parts[1::2], parts[2::2])]


def roadmap(root: Path) -> dict:
    data = tomllib.loads((root / "docs/project/roadmap.toml").read_text(encoding="utf-8"))
    base = REPO + "/blob/main/docs/project/"
    sections = [{"title": s["title"], "items": [inline(i, base) for i in s["items"]]} for s in data["section"]]
    return {"updated": str(data["updated"]), "sections": sections}


def _number(text: str) -> float | None:
    try:
        value = float(text)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def gpu_name(raw: str) -> str:
    name = re.sub(r"\(.*?\)|\b\d+ ?GB\b|NVIDIA GeForce |AMD Radeon (?=RX)|AMD (?=Radeon)| GPU$", "", raw)
    if "VANGOGH" in raw:
        return "Steam Deck"
    return " ".join(name.split()).removesuffix(" GPU")


def _tsv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def _order(version: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", version)]


def _figures(row: dict) -> dict:
    return {
        "reviews": int(row["reviews"]),
        "problems": _number(row["problems_pct"]),
        "logs": int(row["runs"]),
        "speed": _number(row["race_speed"]),
        "fps": _number(row["fps_mean"]),
        "low": _number(row["fps_low1"]),
    }


def parts(root: Path) -> dict[str, dict[str, list[dict]]]:
    """RecompLauncher's aggregates by part of the machine (PARTS), then by the logs they are over: "all" releases, the
    "recent" ones, or one release. A recent row with logs older than those releases says in "from" which it has."""
    recent = recent_releases(root)
    out: dict[str, dict[str, list[dict]]] = {part: {"recent": [], "all": []} for part in PARTS}
    for row in _tsv(root / "docs/project/performance-recomplauncher.tsv"):
        part, _, kind = row["group"].partition("-")
        if part not in PARTS:
            continue
        item = {"name": row["name"], **_figures(row)}
        if kind == "recent" and _order(row["releases"].split("-")[0]) < _order(recent[0]):
            item["from"] = row["releases"].replace("-", "–")
        out[part].setdefault(row["releases"] if kind == "release" else kind or "all", []).append(item)
    return out


def reports_by_release(root: Path) -> list[dict]:
    """RecompLauncher's aggregates of each release, the newest first."""
    out = [
        {"version": row["name"], **_figures(row)}
        for row in _tsv(root / "docs/project/performance-recomplauncher.tsv")
        if row["group"] == "version"
    ]
    return sorted(out, key=lambda r: _order(r["version"]), reverse=True)


def recent_releases(root: Path) -> list[str]:
    """The last RECENT releases with reviews, the oldest first: what the site shows unless another is chosen."""
    return [r["version"] for r in reports_by_release(root)[:RECENT]][::-1]


def _gigabytes(text: str) -> int | None:
    """The memory in what a player wrote, "Ryzen 5800H, 16GB DDR4"."""
    found = re.search(r"\b(\d+) ?GB\b", text or "", re.I)
    return int(found[1]) if found else None


def runs(root: Path) -> list[dict]:
    """The single runs of performance.tsv, the newest rows first."""
    out = []
    for row in _tsv(root / "docs/project/performance.tsv"):
        out.append({
            "version": row["version"],
            "os": row["os"],
            "gpu": gpu_name(row["gpu"]),
            "cpu": re.split(r",| and ram\b", row["cpu"] or "", flags=re.I)[0].removeprefix("CPU: "),
            "ram": _gigabytes(row["cpu"]),
            "lines": int(_number(row["lines"]) or 0),
            "speed": _number(row["race_speed"]),
            "fps": _number(row["fps_mean"]),
            "low": _number(row["fps_low1"]),
        })
    return out[::-1]


def median_speed(rows: list[dict]) -> float | None:
    values = [r["speed"] for r in rows if r["speed"]]
    return statistics.median(values) if values else None


def release(site: Path, offline: bool) -> dict:
    """The latest release from GitHub; the committed snapshot when GitHub does not answer."""
    if not offline:
        try:
            request = urllib.request.Request(API + "/releases/latest")
            if token := os.environ.get("GH_TOKEN"):   # the CI's: shared runners run into GitHub's limit without one
                request.add_header("Authorization", "Bearer " + token)
            with urllib.request.urlopen(request, timeout=20) as reply:
                data = json.load(reply)
            if data.get("assets"):
                return data
        except (OSError, ValueError) as error:
            print(f"release: GitHub did not answer ({error}); using data/release.json")
    return json.loads((site / "data/release.json").read_text(encoding="utf-8"))


def wiki_file(wiki: Path | None, page: str) -> Path | None:
    """The page's file in the wiki clone. Not a link: others can edit the wiki, and a link could name any file here."""
    if not wiki:
        return None
    path = wiki / f"{page}.md"
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(wiki.resolve()):
        return None
    return path


def wiki_entries(wiki: Path | None, page: str) -> list[dict]:
    """A wiki page cut at its headings: every `###` is one entry, grouped by the `##` above it."""
    path = wiki_file(wiki, page)
    if not path:
        return []
    groups: list[dict] = []
    entry = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            groups.append({"title": line[3:].strip(), "lead": [], "entries": []})
            entry = None
        elif line.startswith("### ") and groups:
            entry = {"title": line[4:].strip(), "body": []}
            groups[-1]["entries"].append(entry)
        elif groups:
            (entry["body"] if entry else groups[-1]["lead"]).append(line)
    for group in groups:
        del group["lead"]   # not shown
        group["entries"] = [e for e in group["entries"] if not GAME_FILES.search("\n".join([e["title"], *e["body"]]))]
        for item in group["entries"]:
            item["id"] = slug(f"{page} {item['title']}")
            item["title"] = inline(item["title"], WIKI)
            item["html"] = render("\n".join(item.pop("body")).strip(), WIKI, page)
    return groups
