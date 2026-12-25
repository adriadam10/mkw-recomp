"""The site's pages as HTML. Every visible sentence comes from i18n/<lang>.json; data comes from sources.py."""

from __future__ import annotations

import json
import re
from html import escape, unescape

import download
import home as landing
import inner
import mods
import seo
import wiki
from chrome import DISCORD, footer, header
from sources import REPO

FILES = {"home": "index.html", "how": "how-it-works.html", "log": "changelog.html", "changelog": "changelog.html"}
SHOTS_VERSION = "0.1.27"   # the release the screenshots in shots/ were taken from
SHOTS = ["main", "screen", "graphics", "controls", "sound"]
def href(page: str) -> str:
    return FILES.get(page, page + ".html")


def data_script(ident: str, value) -> str:
    return f'<script type="application/json" id="{ident}">{json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")}</script>'


class Site:
    def __init__(self, lang: str, strings: dict, english: dict, languages: dict, data: dict, url: str, base: str,
                 verify: str = ""):
        self.lang, self.strings, self.english, self.languages = lang, strings, english, languages
        self.data, self.url, self.base, self.verify = data, url, base, verify
        self.root = "" if lang == "en" else "../"

    def t(self, key: str, **values) -> str:
        text = self.strings.get(key) or self.english[key]
        for name, value in values.items():
            text = text.replace("{" + name + "}", str(value))
        return escape(text)

    @property
    def version(self) -> str:
        return self.data["release"]["tag_name"].removeprefix("v")

    @property
    def released(self) -> str:
        return self.data["release"]["published_at"][:10]

    def asset(self, suffix: str) -> dict | None:
        name = f"mkw-recomp-{self.version}-{suffix}"
        return next((a for a in self.data["release"]["assets"] if a["name"] == name), None)

    def released_line(self, key: str) -> str:
        template = self.strings.get(key) or self.english[key]
        date = f'<time data-released datetime="{self.released}">{self.released}</time>'
        return escape(template).replace("{v}", f'<span data-version>{escape(self.version)}</span>').replace("{d}", date)

    # ---- the frame of every page

    def page(self, name: str, body: str, title: str = "", scripts: tuple[str, ...] = (),
             styles: tuple[str, ...] = (), file: str = "", description: str = "") -> str:
        root, local = self.root, ""
        if name == "404":
            root = local = self.base
        elif name == "wiki":   # one English copy, in a folder of its own
            root = local = "../"
        # a page with a lead sentence is described by it, so that no two search results read the same
        lead = re.search(r'<p class="lead">(.*?)</p>', body, re.S)
        if not description and lead and name not in ("home", "wiki"):
            description = escape(unescape(re.sub(r"<[^>]+>", "", lead[1])).strip())
        description = description or self.t("meta.description")
        title = f"{title} | mkw-recomp" if title else self.t("meta.title")
        here = "" if name in ("home", "404") else href(name)
        alternates = "" if name in ("404", "wiki") else "".join(
            f'<link rel="alternate" hreflang="{code}" href="{self.url}{"" if code == "en" else code + "/"}{here}">'
            for code in self.languages
        )
        found = ""
        if name != "404":
            folder = "wiki/" if name == "wiki" else "" if self.lang == "en" else self.lang + "/"
            found = seo.head(url=self.url, path=folder + (file or href(name)), lang=self.lang, title=title,
                             description=description, image=self.url + "assets/share.png")
        if self.verify and name == "home" and self.lang == "en":
            found += f'\n<meta name="google-site-verification" content="{escape(self.verify)}">'
        sheets = "".join(f'<link rel="stylesheet" href="{root}assets/{s}">' for s in ("site.css", *styles))
        extra = "".join(f'<script src="{root}assets/{s}" defer></script>' for s in ("site.js", *scripts))
        return f"""<!doctype html>
<html lang="{self.lang}" class="no-js">
<head>
<meta charset="utf-8">
<script>document.documentElement.classList.remove("no-js")</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<meta name="theme-color" content="#0b0e14">
<meta name="color-scheme" content="dark">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
{found}
<link rel="icon" href="{root}assets/logo.svg" type="image/svg+xml">
{sheets}
{alternates}
{extra}
</head>
<body id="top">
<a class="skip" href="#main">{self.t("nav.skip")}</a>
{header(self, name, root, local)}
<main id="main">
{body}
</main>
{footer(self, name, root, local)}
</body>
</html>
"""

    def head(self, title: str, lead: str) -> str:
        return f'<div class="pagehead"><h1>{title}</h1><p class="lead">{lead}</p></div>'

    def english_note(self, key: str) -> str:
        return "" if self.lang == "en" else f'<p class="note">{self.t(key)}</p>'

    # ---- pages

    def shot(self, name: str, lazy: bool = True) -> str:
        alt = self.t("tour.alt", name=self.strings.get("tour." + name) or self.english["tour." + name])
        extra = ' loading="lazy"' if lazy else ""
        return (f'<img class="shot" src="{self.root}shots/{self.lang}-{name}.webp" width="1280" height="720" '
                f'alt="{alt}"{extra}>')

    def home(self) -> str:
        packages = {}
        for suffix in download.PACKAGES:
            a = self.asset(suffix)
            if a:
                packages[suffix] = {"url": a["browser_download_url"], "size": a["size"]}
        labels = {k: self.strings.get(f"hero.download_{k}") or self.english[f"hero.download_{k}"]
                  for k in ("windows", "linux", "arm")}
        body = "\n".join((
            landing.hero(self, packages),
            data_script("packages", {"files": packages, "labels": labels}),
            landing.launcher(self, SHOTS, SHOTS_VERSION),
            landing.perks(self),
            landing.speed(self),
            landing.frames(self),
            landing.needs(self),
            landing.questions(self),
            landing.community(self, DISCORD),
        ))
        return self.page("home", body, scripts=("home.js",), styles=("home.css",))

    def download(self) -> str:
        return self.page("download", download.body(self), self.t("dl.title"), styles=("inner.css",))

    def performance(self) -> str:
        runs = self.data["runs"]
        reports = self.data["reports"]
        report_heads = "".join(
            f'<th scope="col">{self.t(k)}</th>'
            for k in ("perf.version", "perf.reviews", "perf.problems", "perf.sort.logs", "perf.speed", "perf.avg", "perf.low")
        )
        sent = self.t("perf.rel.lead", reviews=sum(r["reviews"] for r in reports), logs=sum(r["logs"] for r in reports))
        options = lambda values: "".join(f'<option value="{escape(str(v))}">{escape(str(v))}</option>' for v in values)
        systems = "".join(
            f'<option value="{o}">{self.t("perf.os." + o)}</option>' for o in ("windows", "linux", "steamdeck")
        )
        heads = "".join(
            f'<th scope="col">{self.t(k)}</th>'
            for k in ("perf.gpu", "perf.cpu", "perf.ram", "perf.os", "perf.res", "perf.version", "perf.speed",
                      "perf.avg", "perf.low")
        )
        recent = self.data["recent"]
        latest = self.t("perf.recent", n=len(recent), a=recent[0], b=recent[-1])
        by = "".join(f'<option value="{p}">{self.t("perf." + p)}</option>' for p in self.data["parts"])
        numbered = sorted({r["version"] for r in runs if re.fullmatch(r"\d+(\.\d+)+", r["version"])},
                          key=lambda v: [int(n) for n in v.split(".")], reverse=True)
        body = f"""{self.head(self.t("perf.title"), self.t("perf.lead"))}
<section class="band">
  <div class="intro"><h2>{self.t("perf.chart.title")}</h2><p>{self.t("perf.chart.note")}</p></div>
  <div class="controls">
    <label>{self.t("perf.by")}<select id="card-by">{by}</select></label>
    <label>{self.t("perf.version")}<select id="card-release" data-few="{self.t("perf.few")}"><option value="recent">{latest}</option><option value="all">{self.t("perf.all")}</option>{options(r["version"] for r in reports)}</select></label>
    <label>{self.t("perf.filter")}<input type="search" id="card-filter" autocomplete="off"></label>
    <label>{self.t("perf.sort")}<select id="card-sort">
      <option value="fps">{self.t("perf.sort.fps")}</option><option value="low">{self.t("perf.sort.low")}</option>
      <option value="logs">{self.t("perf.sort.logs")}</option><option value="name">{self.t("perf.sort.name")}</option>
    </select></label>
    <button type="button" id="card-view" aria-pressed="false" data-table="{self.t("perf.table")}" data-chart="{self.t("perf.chart")}">{self.t("perf.table")}</button>
  </div>
  <p class="legend"><span class="key-avg"></span>{self.t("perf.avg")}<span class="key-low"></span>{self.t("perf.low")}</p>
  <noscript><p><a href="{REPO}/blob/main/docs/project/performance.md">{self.t("run.all")}</a></p></noscript>
  <div id="chart" dir="ltr" data-reviews="{self.t("perf.reviews")}" data-problems="{self.t("perf.problems")}" data-avg="{self.t("perf.avg")}" data-low="{self.t("perf.low")}" data-logs="{self.t("perf.sort.logs")}" data-speed="{self.t("perf.speed")}" data-releases="{self.t("perf.version")}" data-count="{self.t("perf.n")}"></div>
  <div id="card-table" class="scroll" tabindex="0" hidden></div>
</section>
<section class="band">
  <div class="intro"><h2>{self.t("perf.rel.title")}</h2><p>{sent}</p></div>
  <div class="scroll tall" tabindex="0"><table id="releases"><thead><tr>{report_heads}</tr></thead><tbody></tbody></table></div>
  <p><a href="https://recomplauncher.com/game/mkw-recomp">recomplauncher.com</a></p>
</section>
<section class="band">
  <div class="intro"><h2>{self.t("perf.runs.title")}</h2><p>{self.t("perf.runs.lead")}</p></div>
  <div class="controls">
    <label>{self.t("perf.version")}<select id="f-version"><option value="recent">{latest}</option><option value="">{self.t("perf.all")}</option>{options(numbered)}</select></label>
    <label>{self.t("perf.gpu")}<select id="f-gpu"><option value="">{self.t("perf.any")}</option>{options(sorted({r["gpu"] for r in runs}))}</select></label>
    <label>{self.t("perf.os")}<select id="f-os"><option value="">{self.t("perf.any")}</option>{systems}</select></label>
    <label>{self.t("perf.res")}<select id="f-lines"><option value="">{self.t("perf.any")}</option>{options(sorted({r["lines"] for r in runs if r["lines"]}))}</select></label>
  </div>
  <p id="run-count" aria-live="polite" data-template="{self.t("perf.count")}" data-none="{self.t("perf.none")}"></p>
  <div class="scroll tall" tabindex="0"><table id="runs"><thead><tr>{heads}</tr></thead><tbody></tbody></table></div>
  <p><a href="{REPO}/issues/new?template=performance.yml">{self.t("perf.add")}</a></p>
</section>
{data_script("parts", self.data["parts"])}
{data_script("recent", recent)}
{data_script("run-data", runs)}
{data_script("release-data", reports)}
"""
        return self.page("performance", body, self.t("perf.title"), ("perf.js",))

    def help(self) -> str:
        return self.page("help", inner.help_body(self), self.t("help.title"), ("inner.js",), ("inner.css",))

    def issues(self) -> str:
        return self.page("issues", inner.issues_body(self), self.t("issues.title"), ("issues.js",), ("inner.css",))

    def mods(self) -> str:
        return self.page("mods", mods.body(self), self.t("mods.title"), ("mods.js",), ("inner.css", "extra.css"))

    def changelog(self) -> str:
        return self.page("changelog", inner.changelog_body(self), self.t("log.title"), ("inner.js",), ("inner.css",))

    def roadmap(self) -> str:
        road = self.data["roadmap"]
        sections = "".join(
            f'<li><h2>{escape(s["title"])}</h2><ul>{"".join(f"<li>{i}</li>" for i in s["items"])}</ul></li>'
            for s in road["sections"]
        )
        body = f"""{self.head(self.t("road.title"), self.t("road.lead", d=f"\u2066{road['updated']}\u2069"))}
{self.english_note("road.english")}
<section class="band"><ol class="road" lang="en" dir="ltr">{sections}</ol></section>
"""
        return self.page("roadmap", body, self.t("road.title"))

    def how(self) -> str:
        return self.page("how", inner.how_body(self), self.t("how.title"), styles=("inner.css",))

    def contribute(self) -> str:
        return self.page("contribute", inner.contribute_body(self), self.t("con.title"), styles=("inner.css",))

    def wiki_page(self, page: dict, all_pages: list[dict]) -> str:
        title = self.t("wiki.title") if page["slug"] == "home" else escape(page["title"])
        start = " ".join(page["text"].split())
        start = start if len(start) <= 155 else start[:155].rsplit(" ", 1)[0]
        description = escape(start) or self.t("wiki.lead")
        return self.page("wiki", wiki.body(page, all_pages, self.t), title, ("wiki.js",), ("inner.css", "extra.css"),
                         wiki.filename(page["slug"]), description)

    def not_found(self) -> str:
        body = f"""{self.head(self.t("nf.title"), self.t("nf.body"))}
<section class="band"><p><a class="btn small" href="{self.base}index.html">{self.t("nf.back")}</a></p></section>
"""
        return self.page("404", body, self.t("nf.title"))
