"""The project's wiki as pages of the site.

Why: the guides are written and kept in the GitHub wiki; the site shows them where a search finds them, without
anything on getting or preparing game files (sources.GAME_FILES: such a section is left out, the wiki keeps it).
The layout is a documentation wiki's: grouped pages and a search on the left, the article with breadcrumbs, previous
and next, and its headings on the right.

Run through generate.py; pages() reads a wiki clone, body() lays one page out.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from html import escape, unescape
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt

import sources

# (file in the wiki, title), in the order of the wiki's sidebar; no other file is published
ALLOWED = [
    ("Home", "Home"), ("Installation", "Installation"), ("Settings-and-mkw.ini", "Settings and mkw.ini"),
    ("Controls", "Controls"), ("Racing-wheels", "Racing wheels"), ("LAN-play", "LAN play"),
    ("Steam-Deck", "Steam Deck"), ("Mods", "Mods"), ("Writing-a-plugin", "Writing a plugin"),
    ("Troubleshooting", "Troubleshooting"), ("FAQ", "FAQ"), ("Reporting-a-bug", "Reporting a bug"),
]  # fmt: skip
STEMS = {sources.slug(stem): stem for stem, _ in ALLOWED}
# the sidebar's groups, each a run of ALLOWED; the string wiki.group.<key> names it and wiki.about.<slug> a page
GROUPS = {
    "start": ("installation", "settings-and-mkw-ini", "controls"),
    "play": ("racing-wheels", "lan-play", "steam-deck"),
    "mod": ("mods", "writing-a-plugin"),
    "help": ("troubleshooting", "faq", "reporting-a-bug"),
}
GROUP_OF = {page_slug: group for group, members in GROUPS.items() for page_slug in members}
RESERVED_IDS = {"main", "nav", "wiki-q", "wiki-side", "wiki-results", "wiki-index"}   # already around the article
SECTION = re.compile(r'<h[2-6] id="([^"]*)">(.*?)</h[2-6]>', re.S)
HEADING = re.compile(r"<h([1-6])>(.*?)</h\1>", re.S)
LINK = re.compile(rf'href="{re.escape(sources.WIKI)}/([^"#?/]+)(#[^"]*)?"')

_md = MarkdownIt("commonmark", {"html": False}).enable("table")


def filename(page_slug: str) -> str:
    return "index.html" if page_slug == "home" else f"{page_slug}.html"


def _plain(html: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", html)).strip()


def _split(text: str) -> tuple[str, list[tuple[int, str, str]]]:
    """The text before the first heading, then (level, heading, body) of every section."""
    lines = text.split("\n")
    marks = [(int(tok.tag[1]), *tok.map) for tok in _md.parse(text) if tok.type == "heading_open" and tok.level == 0]
    ends = [start for _, start, _ in marks[1:]] + [len(lines)]
    preamble = "\n".join(lines[: marks[0][1] if marks else len(lines)])
    return preamble, [
        (level, "\n".join(lines[start:after]), "\n".join(lines[after:end]))
        for (level, start, after), end in zip(marks, ends)
    ]


def _speaks_of_game_files(source: str, stem: str) -> bool:
    # as written, and as read: an entity or emphasis inside a word must not hide it
    return bool(
        sources.GAME_FILES.search(source)
        or sources.GAME_FILES.search(_plain(sources.render(source, sources.WIKI, stem)))
    )


def _publishable(text: str, stem: str) -> str:
    """The page's Markdown without the sections on game files (with their subsections); "" when nothing is left."""
    preamble, sections = _split(text.replace("\r\n", "\n").replace("\r", "\n"))
    if _speaks_of_game_files(preamble, stem):
        preamble = ""
    kept: list[tuple[int, str, str]] = []
    dropped_level = 0
    for level, heading, body in sections:
        if dropped_level and level > dropped_level:
            continue
        dropped_level = level if _speaks_of_game_files(f"{heading}\n{body}", stem) else 0
        if not dropped_level:
            kept.append((level, heading, body))
    # from the end, so that a heading stays only for its own text or a subsection that stays
    useful: list[tuple[int, str, str]] = []
    for level, heading, body in reversed(kept):
        if body.strip() or (useful and useful[0][0] > level):
            useful.insert(0, (level, heading, body))
    if not useful and not preamble.strip():
        return ""
    return "\n\n".join([preamble, *(f"{heading}\n{body}" for _, heading, body in useful)])


def _number_headings(html: str) -> tuple[str, list[tuple[str, str]], dict[str, str]]:
    """Ids for the headings: html, [(id, title)], and {GitHub's anchor: id} for the links written for the wiki."""
    headings: list[tuple[str, str]] = []
    anchors: dict[str, str] = {}
    used = set(RESERVED_IDS)
    seen: dict[str, int] = {}

    def number(match: re.Match[str]) -> str:
        title = _plain(match[2])
        base = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") or "section"
        count = seen.get(base, 0)
        seen[base] = count + 1
        anchor = f"{base}-{count}" if count else base
        ident = anchor
        while ident in used:
            ident += "-x"
        used.add(ident)
        anchors.setdefault(anchor, ident)
        headings.append((ident, title))
        level = max(2, int(match[1]))   # the page's title is its h1
        return f'<h{level} id="{ident}">{match[2]}</h{level}>'

    return HEADING.sub(number, html), headings, anchors


def _localise(html: str, here: str, anchors_of: dict[str, dict[str, str]]) -> str:
    """Links into the wiki point at the site's own page; what the site does not show stays on GitHub."""

    def local(match: re.Match[str]) -> str:
        target = sources.slug(unquote(match[1]))
        if target not in anchors_of or STEMS[target] != unquote(match[1]):
            return match[0]
        anchor = unquote(match[2][1:]).lower() if match[2] else ""
        if not anchor:
            return f'href="{filename(target)}"'
        if anchor not in anchors_of[target]:
            return match[0]
        page = "" if target == here else filename(target)
        return f'href="{page}#{escape(anchors_of[target][anchor])}"'

    return LINK.sub(local, html)


def pages(wiki_dir: Path | None) -> list[dict]:
    """The publishable pages: {slug, title, html, headings: [(id, title)], text}; "home" first, [] without a wiki."""
    if not wiki_dir or not wiki_dir.is_dir():
        return []
    found, anchors_of = [], {}
    for stem, title in ALLOWED:
        path = sources.wiki_file(wiki_dir, stem)
        if not path:
            continue
        written = path.read_text(encoding="utf-8")
        source = _publishable(written, stem)
        # the home page is the index: it is there even when none of its own text is
        if not source and stem != "Home":
            continue
        html, headings, anchors = _number_headings(sources.render(source, sources.WIKI, stem))
        ident = sources.slug(stem)
        anchors_of[ident] = anchors
        partial = _speaks_of_game_files(written, stem)
        found.append({"slug": ident, "title": title, "html": html, "headings": headings, "partial": partial})
    if not any(p["slug"] != "home" or p["html"].strip() for p in found):
        return []
    if found[0]["slug"] != "home":
        anchors_of["home"] = {}
        found.insert(0, {"slug": "home", "title": "Home", "html": "", "headings": []})
    out = []
    for page in found:
        html = _localise(page["html"], page["slug"], anchors_of)
        out.append(page | {"html": html, "text": _plain(html)})
    return out


def _sections(page: dict) -> list[list[str]]:
    """[slug, anchor, heading, text] of the part before the first heading and of every heading's part."""
    parts = SECTION.split(page["html"])
    found = [("", "", parts[0]), *zip(parts[1::3], parts[2::3], parts[3::3])]
    rows = [[page["slug"], anchor, _plain(title), " ".join(_plain(chunk).split())] for anchor, title, chunk in found]
    return [row for row in rows if row[2] or row[3]]


def _index(published: list[dict], t: Callable[..., str]) -> str:
    """What assets/wiki.js searches: the text of every page, in the page itself so that it needs no request."""
    data = {
        "pages": {
            p["slug"]: [p["title"], unescape(t(f"wiki.group.{GROUP_OF[p['slug']]}")), filename(p["slug"])]
            for p in published
        },
        "sections": [row for p in published for row in _sections(p)],
    }
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/json" id="wiki-index">{text}</script>'


def _grouped(published: list[dict]) -> list[tuple[str, list[dict]]]:
    groups = [(group, [p for p in published if GROUP_OF[p["slug"]] == group]) for group in GROUPS]
    return [(group, members) for group, members in groups if members]


def _current(page: dict, target: str) -> str:
    return ' aria-current="page"' if page["slug"] == target else ""


def _sidebar(page: dict, published: list[dict], t: Callable[..., str]) -> str:
    """The search box, then the pages under their groups."""
    groups = "".join(
        f'<p class="wiki-group">{t(f"wiki.group.{group}")}</p><ul lang="en" dir="ltr">'
        + "".join(
            f'<li><a href="{filename(p["slug"])}"{_current(page, p["slug"])}>{escape(p["title"])}</a></li>'
            for p in members
        )
        + "</ul>"
        for group, members in _grouped(published)
    )
    search = t("wiki.filter")
    return f"""<aside class="wiki-side" id="wiki-side">
    <input type="search" id="wiki-q" autocomplete="off" aria-label="{search}" placeholder="{search}">
    <p class="wiki-none" role="status" hidden>{t("wiki.none")}</p>
    <ol class="wiki-results" id="wiki-results" lang="en" dir="ltr" hidden></ol>
    <nav class="wiki-nav" aria-label="{t("wiki.pages")}">
      <a href="{filename("home")}"{_current(page, "home")}>{t("wiki.home")}</a>{groups}
    </nav>
  </aside>"""


def _contents(page: dict, t: Callable[..., str]) -> str:
    """The page's own headings, two levels of them; wiki.js marks the one being read."""
    levels = {ident: level for level, ident in re.findall(r'<h([2-6]) id="([^"]*)"', page["html"])}
    items = "".join(
        f'<li class="level-{levels.get(ident, "2")}"><a href="#{escape(ident)}">{escape(title)}</a></li>'
        for ident, title in page["headings"] if levels.get(ident, "2") in ("2", "3")
    )
    if not items:
        return ""
    return (
        f'<details class="wiki-toc" open><summary>{t("wiki.toc")}</summary>'
        f'<nav aria-label="{t("wiki.toc")}"><ul lang="en" dir="ltr">{items}</ul></nav></details>'
    )


def _pager(page: dict, published: list[dict], t: Callable[..., str]) -> str:
    """The pages before and after this one, in the sidebar's order."""
    order = [p for _, members in _grouped(published) for p in members]
    at = next((i for i, p in enumerate(order) if p["slug"] == page["slug"]), None)
    if at is None:
        return ""
    links = "".join(
        f'<a class="{side}" href="{filename(order[i]["slug"])}"><span>{t(f"wiki.{side}")}</span>'
        f'<b lang="en" dir="ltr">{escape(order[i]["title"])}</b></a>'
        for side, i in (("prev", at - 1), ("next", at + 1)) if 0 <= i < len(order)
    )
    return f'<nav class="wiki-pager" aria-label="{t("wiki.pages")}">{links}</nav>'


def _listing(published: list[dict], t: Callable[..., str]) -> str:
    """The main page: every page under its group, with one line on what it holds."""
    groups = "".join(
        f'<h2>{t(f"wiki.group.{group}")}</h2><ul>'
        + "".join(
            f'<li><a href="{filename(p["slug"])}" lang="en" dir="ltr">{escape(p["title"])}</a>'
            f'<span>{t("wiki.about." + p["slug"])}</span></li>'
            for p in members
        )
        + "</ul>"
        for group, members in _grouped(published)
    )
    return f'<div class="wiki-index">{groups}</div>'


def body(page: dict, all_pages: list[dict], t: Callable[..., str]) -> str:
    """One page of the wiki; the "home" page is the main page, under the title every page of the site has."""
    home = page["slug"] == "home"
    published = [p for p in all_pages if p["slug"] != "home"]
    stem = STEMS[page["slug"]]
    edit = f'<a class="wiki-edit" href="{sources.WIKI}/{stem}/_edit">{t("wiki.edit")}</a>'
    partial = (f'<p class="note-i"><a href="{sources.WIKI}/{stem}">{t("wiki.partial")}</a></p>'
               if page.get("partial") else "")
    article = f'<article class="wiki-article prose" lang="en" dir="ltr">{page["html"]}</article>'
    head = ""
    if home:
        head = f'<div class="pagehead wiki-head"><h1>{t("wiki.title")}</h1><p class="lead">{t("wiki.lead")}</p></div>'
        main = f'{_listing(published, t)}\n    {article}\n    {partial}<p class="wiki-foot">{edit}</p>'
    else:
        group = GROUP_OF[page["slug"]]
        main = f"""<header class="wiki-title">
      <p class="crumbs"><a href="{filename("home")}">{t("wiki.title")}</a> <span>/</span> <span>{t(f"wiki.group.{group}")}</span></p>
      <div><h1>{escape(page["title"])}</h1>{edit}</div>
    </header>
    {_contents(page, t)}
    <div class="wiki-body">{article}{partial}{_pager(page, published, t)}</div>"""
    return f"""{head}
<div class="wiki-shell{" wiki-front" if home else ""}" data-wiki>
  <button type="button" class="wiki-open" aria-expanded="false" aria-controls="wiki-side">{t("wiki.pages")}</button>
  {_sidebar(page, published, t)}
  <div class="wiki-main">
    {main}
  </div>
</div>
{_index(published, t)}
"""
