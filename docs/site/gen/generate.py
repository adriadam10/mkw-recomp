#!/usr/bin/env python3
"""Builds the project's website into build/site: plain HTML, CSS and JavaScript for GitHub Pages.

Why: players look for a download, their graphics card and their error message; the repository answers all three,
spread over files that are read on GitHub. The site shows the same files, so it says nothing that they do not.

Usage: uv run docs/site/gen/generate.py [--out build/site] [--wiki DIR] [--offline] [--url ADDRESS]
       --wiki DIR   a clone of the repository's wiki, for the questions and troubleshooting of the help page
       --offline    do not ask GitHub or GameBanana; use data/release.json and data/mods.json
       --url        where the site is published (for search engines and link previews); the workflow passes it
       GOOGLE_SITE_VERIFICATION  in the environment: the Search Console token for the home page
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mods  # noqa: E402
import seo  # noqa: E402
import sources  # noqa: E402
import wiki as wiki_pages  # noqa: E402
from pages import SHOTS, Site, href  # noqa: E402

SITE = HERE.parent
ROOT = SITE.parents[1]
URL = "https://adriadam10.github.io/mkw-recomp/"
BASE = urlsplit(URL).path
# the order of the language menu
ORDER = ["en", "es", "pt-BR", "pt-PT", "de", "fr", "it", "ja", "ko", "zh-CN", "vi", "hi", "ar"]


def load_strings() -> dict[str, dict]:
    found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (SITE / "i18n").glob("*.json")}
    return {code: found[code] for code in ORDER if code in found}


def address(url: str) -> str:
    """The published address with one closing slash; anything that is not a web address is refused."""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.netloc or parts.query or parts.fragment or set(url) & set('"<> '):
        raise SystemExit(f"site: --url {url!r} is not a https address")
    return url.strip().rstrip("/") + "/"


def build(out: Path, wiki: Path | None = None, offline: bool = True, url: str = URL, verify: str = "") -> list[Path]:
    url = address(url)
    if verify and not re.fullmatch(r"[\w\-]{20,100}", verify):
        raise SystemExit("site: GOOGLE_SITE_VERIFICATION is not a Search Console token")
    strings = load_strings()
    english = strings["en"]
    data = {
        "release": sources.release(SITE, offline),
        "changelog": sources.changelog(ROOT),
        "roadmap": sources.roadmap(ROOT),
        "cards": sources.cards(ROOT),
        "runs": sources.runs(ROOT),
        "releases": sources.releases_of_the_cards(ROOT),
        "reports": sources.reports_by_release(ROOT),
        "faq": sources.wiki_entries(wiki, "FAQ"),
        "trouble": sources.wiki_entries(wiki, "Troubleshooting"),
        "mods": mods.load(SITE, offline),
    }
    # only a folder this script wrote (it has .nojekyll) or an empty one is replaced
    if out.exists() and any(out.iterdir()) and not (out / ".nojekyll").is_file():
        raise SystemExit(f"site: {out} is not empty and was not written by this script; choose another --out")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(SITE / "assets", out / "assets", ignore=shutil.ignore_patterns("README.md"))
    shutil.copy(ROOT / "docs/images/logo.svg", out / "assets/logo.svg")
    shutil.copytree(SITE / "shots", out / "shots", ignore=shutil.ignore_patterns("README.md"))
    (out / ".nojekyll").write_text("", encoding="utf-8")

    languages = {code: table["meta.lang_name"] for code, table in strings.items()}
    written = []
    for code, table in strings.items():
        # a language without screenshots of its own shows the English ones
        for shot in SHOTS:
            target = out / "shots" / f"{code}-{shot}.webp"
            if not target.exists():
                shutil.copy(out / "shots" / f"en-{shot}.webp", target)
        site = Site(code, table, english, languages, data, url, urlsplit(url).path, verify)
        folder = out if code == "en" else out / code
        folder.mkdir(exist_ok=True)
        pages = {
            "home": site.home, "download": site.download, "performance": site.performance, "help": site.help,
            "issues": site.issues, "mods": site.mods, "changelog": site.changelog, "roadmap": site.roadmap,
            "how": site.how, "contribute": site.contribute,
        }  # fmt: skip
        for name, make in pages.items():
            path = folder / href(name)
            path.write_text(make(), encoding="utf-8")
            written.append(path)
        if code == "en":
            (out / "404.html").write_text(site.not_found(), encoding="utf-8")
            written.append(out / "404.html")
            written += write_wiki(out, site, wiki)
    listed = [p.relative_to(out).as_posix() for p in written if p.name != "404.html"]
    (out / "sitemap.xml").write_text(seo.sitemap(url, listed), encoding="utf-8")
    return written


def write_wiki(out: Path, site: Site, clone: Path | None) -> list[Path]:
    """The wiki as English pages in wiki/; without a clone, one page that sends the reader to GitHub."""
    found = wiki_pages.pages(clone) or [{
        "slug": "home", "title": "Home", "headings": [], "text": "",
        "html": f'<p><a href="{sources.WIKI}">{sources.WIKI}</a></p>',
    }]
    folder = out / "wiki"
    folder.mkdir()
    written = []
    for page in found:
        path = folder / wiki_pages.filename(page["slug"])
        path.write_text(site.wiki_page(page, found), encoding="utf-8")
        written.append(path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "build/site")
    parser.add_argument("--wiki", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--url", default=URL)
    args = parser.parse_args()
    verify = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    pages = build(args.out.resolve(), args.wiki, args.offline, args.url, verify)
    print(f"site: {len(pages)} pages in {args.out}")


if __name__ == "__main__":
    main()
