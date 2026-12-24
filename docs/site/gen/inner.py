"""The bodies of the help, issues, changelog, how it works and contribute pages; assets/inner.css styles them.

Why: these pages hold far more than a reader wants at once. Each shows a little and keeps the rest one click away,
and everything stays readable without JavaScript: assets/inner.js only hides what the reader has not asked for.
Content sits on the page, ordered by headings, space and thin rules: no cards or plates.

Used by pages.py, which frames what these functions return.
"""

from __future__ import annotations

import re
from html import escape, unescape

from chrome import DISCORD
from icons import icon
from sources import REPO, WIKI, slug

HELP_TOPICS = (("faq", "faq", "help.faq"), ("trouble", "troubleshooting", "help.trouble"))
STORY = ("copy", "translate", "compile", "graphics", "play")
NOTES = f"{REPO}/blob/main/"


# ---- help

def _topics(site) -> list[tuple[str, str, list[tuple[str, dict]]]]:
    """(kind's string key, kind, [(id, group)]) for the wiki pages that have something to show."""
    found = []
    for data, page, key in HELP_TOPICS:
        groups = [(f"topic-{slug(page + ' ' + g['title'])}", g) for g in site.data[data] if g["entries"]]
        if groups:
            found.append((key, page, groups))
    return found


def _topic_nav(site, topics) -> str:
    """The topics twice: a list beside the answers on a wide screen, a select on a phone (inner.css shows one)."""
    lists, options = [], []
    for key, _, groups in topics:
        links = "".join(
            f'<li><a class="topic-link" href="#{ident}"><span lang="en" dir="ltr">{escape(g["title"])}</span>'
            f'<small>{len(g["entries"])}</small></a></li>'
            for ident, g in groups
        )
        lists.append(f'<p class="topic-kind">{site.t(key)}</p><ul>{links}</ul>')
        choices = "".join(f'<option value="{ident}">{escape(g["title"])} ({len(g["entries"])})</option>'
                          for ident, g in groups)
        options.append(f'<optgroup label="{site.t(key)}">{choices}</optgroup>')
    return (f'<nav class="topics" aria-label="{site.t("help.topics")}">'
            f'<select id="topic-select" aria-label="{site.t("help.topics")}">{"".join(options)}</select>'
            f'<div class="topic-list">{"".join(lists)}</div></nav>')


def _topic(site, key: str, ident: str, group: dict) -> str:
    items = "".join(
        f'<details id="{e["id"]}"><summary>{e["title"]}{icon("down")}</summary><div class="prose">{e["html"]}</div></details>'
        for e in group["entries"]
    )
    return (f'<section class="topic" id="{ident}" aria-labelledby="{ident}-title"><p class="kind">{site.t(key)}</p>'
            f'<h2 id="{ident}-title" lang="en" dir="ltr">{escape(group["title"])}</h2>'
            f'<div lang="en" dir="ltr">{items}</div></section>')


def help_body(site) -> str:
    topics = _topics(site)
    links = "".join(
        f'<li><a href="{url}">{label}</a></li>'
        for url, label in ((WIKI, site.t("help.wiki")), (f"{WIKI}/Installation", site.t("steps.guide")),
                           (DISCORD, "Discord"))
    )
    content = ""
    if topics:
        sections = "".join(_topic(site, key, ident, g) for key, _, groups in topics for ident, g in groups)
        content = f"""<div class="help-search">
    <input type="search" id="q" autocomplete="off" aria-label="{site.t("help.search")}" placeholder="{site.t("help.search")}">
    <p id="q-count" role="status" data-template="{site.t("help.count")}"></p>
  </div>
  <div class="help-cols">
    {_topic_nav(site, topics)}
    <div class="answers">{site.english_note("help.english")}<p id="q-none" hidden aria-live="polite">{site.t("help.none")}</p>{sections}</div>
  </div>
  """
    return f"""{site.head(site.t("help.title"), site.t("help.lead"))}
<section class="band inner help">
  {content}<ul class="help-more">{links}</ul>
</section>
"""


# ---- issues

def issues_body(site) -> str:
    attrs = " ".join(
        f'data-{k}="{site.t("issues." + k)}"' for k in ("loading", "failed", "empty", "comments", "opened", "count")
    )
    everything = f'<a href="{REPO}/issues">{site.t("issues.all")}</a>'
    search, labels = site.t("issues.search"), site.t("issues.labels")
    return f"""{site.head(site.t("issues.title"), site.t("issues.lead"))}
<section class="band inner open-issues">
  <div class="sectionhead"><h2>{site.t("issues.open")}</h2>{everything}</div>
  <noscript><p>{everything}</p></noscript>
  <div class="issue-app">
    <div id="issue-tools" class="issue-tools" hidden>
      <input type="search" id="issue-q" autocomplete="off" aria-label="{search}" placeholder="{search}">
      <select id="issue-labels" aria-label="{labels}" data-all="{site.t("issues.all_labels")}"></select>
    </div>
    <p id="issue-state" role="status" {attrs}>{site.t("issues.loading")}</p>
    <p id="issue-fallback" hidden>{everything}</p>
    <ul id="issue-list" class="issue-rows"></ul>
    <button type="button" id="issue-more" class="btn ghost small" hidden>{site.t("issues.more")}</button>
  </div>
</section>
<section class="band inner">
  <h2>{site.t("issues.report.title")}</h2>
  <p>{site.t("issues.report.body")}</p>
  <p class="actions"><a class="btn small" href="{REPO}/issues/new/choose">{site.t("issues.report.bug")}</a>
  <a class="quiet" href="{REPO}/discussions/categories/q-a">{site.t("issues.report.ask")}</a></p>
</section>
"""


# ---- changelog

def _anchor(version: str) -> str:
    return escape("v" + version.replace(".", "-"))


def _split(html: str) -> tuple[str, str]:
    """A release's notes as (summary paragraph, everything after it)."""
    found = re.match(r"\s*(<p>.*?</p>)\s*(.*)", html, re.S)
    return (found[1], found[2]) if found else ("", html)


def _latest(site, entry: dict) -> str:
    summary, rest = _split(entry["html"])
    date = ""
    if entry["version"] == site.version:   # the date is the release snapshot's: only its own notes may carry it
        stamp = f'<time datetime="{site.released}">{site.released}</time>'
        date = f'<p class="date">{site.t("log.released").replace("{d}", stamp)}</p>'
    return f"""<article class="release" id="{_anchor(entry["version"])}">
    <p class="kind">{site.t("log.latest")}</p>
    <h2 dir="ltr">{escape(entry["version"])}</h2>
    {date}
    <div class="summary prose" lang="en" dir="ltr">{summary}</div>
    <details class="notes"><summary>{site.t("log.notes")}{icon("down")}</summary><div class="prose" lang="en" dir="ltr">{rest}</div></details>
    <p class="actions"><a class="btn small" href="download.html">{site.t("nav.download")}</a></p>
  </article>"""


def _older(entry: dict) -> str:
    gist = escape(unescape(re.sub(r"<[^>]+>", "", _split(entry["html"])[0])))
    return (f'<li><details id="{_anchor(entry["version"])}"><summary><b dir="ltr">{escape(entry["version"])}</b>'
            f'<span class="gist" lang="en" dir="ltr">{gist}</span>{icon("down")}</summary>'
            f'<div class="prose" lang="en" dir="ltr">{entry["html"]}</div></details></li>')


def changelog_body(site) -> str:
    entries = site.data["changelog"]
    head = f"""{site.head(site.t("log.title"), site.t("log.lead"))}
{site.english_note("log.english")}"""
    if not entries:
        return head
    jump = "".join(f'<a class="chip" href="#{_anchor(e["version"])}">{escape(e["version"])}</a>' for e in entries)
    return f"""{head}
<section class="band inner">
  {_latest(site, entries[0])}
</section>
<section class="band inner">
  <div class="sectionhead"><h2>{site.t("dl.older")}</h2>
    <details class="jump-to"><summary>{site.t("log.jump")}{icon("down")}</summary><nav class="chips" aria-label="{site.t("log.jump")}" dir="ltr">{jump}</nav></details></div>
  <ol class="timeline">{"".join(_older(e) for e in entries[1:])}</ol>
  <button type="button" id="log-more" class="btn ghost small" hidden>{site.t("log.older")}</button>
</section>
"""


# ---- how it works

def _table(kind: str, heads: tuple[str, str], rows: list[tuple[str, str]]) -> str:
    cells = "".join(f"<tr><td>{left}</td><td>{right}</td></tr>" for left, right in rows)
    return (f'<table class="compare {kind}"><thead><tr><th scope="col">{heads[0]}</th><th scope="col">{heads[1]}</th>'
            f"</tr></thead><tbody>{cells}</tbody></table>")


def how_body(site) -> str:
    t = site.t
    story = "".join(f"<li><h3>{t(f'how.step.{k}')}</h3><p>{t(f'how.step.{k}.v')}</p></li>" for k in STORY)
    versus = _table("versus", (t("how.vs.emu"), "MKW Recomp"),
                    [(t(f"how.vs.emu.{i}"), t(f"how.vs.ours.{i}")) for i in range(1, 4)])
    parts = _table("parts", (t("how.in"), t("how.out")),
                   [(t(f"how.{k}"), t(f"how.{k}.out")) for k in ("code", "gfx", "shader", "sdk", "assets")])
    return f"""{site.head(t("how.title"), t("how.lead"))}
<section class="band inner section">
  <h2>{t("how.story.title")}</h2>
  <div><ol class="story">{story}</ol>
    <p class="after">{t("how.once")}</p></div>
</section>
<section class="band inner section">
  <h2>{t("how.vs.title")}</h2>
  <div><p>{t("how.emu.body")}</p>
    {versus}
    <details class="curious"><summary>{t("how.curious")}{icon("down")}</summary>
      {parts}
      <p><a href="{NOTES}ARCHITECTURE.md">{t("how.deeper")}</a></p>
    </details></div>
</section>
<section class="band inner section">
  <h2>{t("how.ai.title")}</h2>
  <p>{t("how.ai.body")}</p>
</section>
"""


# ---- contribute

def _way(title: str, body: str, links: tuple[tuple[str, str], ...]) -> str:
    anchors = "".join(f'<a href="{url}">{label}</a>' for url, label in links)
    return f'<div><dt>{title}</dt><dd><p>{body}</p><p class="links">{anchors}</p></dd></div>'


def _ways(site) -> str:
    t = site.t
    return "".join((
        _way(t("con.code.title"), t("con.code.body"), (
            (f"{REPO}/contribute", t("con.first")), ("roadmap.html", t("nav.roadmap")),
            (f"{NOTES}tools/build/README.md", t("con.build")))),
        _way(t("con.translate.title"), t("con.translate.body"), ((f"{REPO}/tree/main/i18n", "i18n"),)),
        _way(t("con.perf.title"), t("con.perf.body"), (
            (f"{REPO}/issues/new?template=performance.yml", t("perf.add")),)),
        _way(t("con.bug.title"), t("issues.report.body"), (
            (f"{REPO}/issues/new/choose", t("issues.report.bug")), ("issues.html", t("nav.issues")))),
        _way(t("nav.wiki"), t("con.wiki.body"), ((WIKI, t("help.wiki")),)),
        _way(t("con.discord.title"), t("con.discord.body"), ((DISCORD, t("cta.discord")),)),
        _way(t("con.logic.title"), t("con.logic.body"), ((f"{REPO}/tree/main/docs/logic-hz", "docs/logic-hz"),)),
    ))


def contribute_body(site) -> str:
    commands = {2: "git config core.hooksPath tools/git", 4: "ruff check\nuv run tools/docs/check.py"}
    steps = "".join(
        f'<li><h3>{site.t(f"con.pr.{i}")}</h3><p>{site.t(f"con.pr.{i}.v")}</p>'
        + (f'<pre dir="ltr"><code>{commands[i]}</code></pre>' if i in commands else "")
        + "</li>"
        for i in range(1, 6)
    )
    rules = "".join(f"<li>{site.t(f'con.rules.{i}')}</li>" for i in range(1, 6))
    return f"""{site.head(site.t("con.title"), site.t("con.lead"))}
<section class="band inner section">
  <h2>{site.t("con.ways")}</h2>
  <dl class="ways">{_ways(site)}</dl>
</section>
<section class="band inner section">
  <h2>{site.t("con.pr.title")}</h2>
  <div><ol class="steps">{steps}</ol>
    <p class="actions"><a class="btn small" href="{NOTES}CONTRIBUTING.md">{site.t("con.guide")}</a>
    <a class="quiet" href="{NOTES}AGENTS.md">{site.t("con.agents")}</a></p></div>
</section>
<section class="band inner section">
  <h2>{site.t("con.rules.title")}</h2>
  <ul class="ticks rules">{rules}</ul>
</section>
"""
