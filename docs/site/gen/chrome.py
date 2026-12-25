"""The frame every page shares: the header with its drop-down menus and the footer.

`root` leads from the page to the site's root (styles, scripts, pictures, the wiki); `local` leads to the pages of the
page's own language. They differ on the wiki, which is English only and sits in a folder of its own.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from icons import icon
from sources import REPO

if TYPE_CHECKING:
    from pages import Site

DISCORD = "https://discord.gg/8uYBkjQkEg"
ARCHIVE = "https://archive.org/search?query=subject%3A%22mkw-recomp%22"
# (menu label, its pages); a menu with one page is shown as a plain link
MENUS = (
    ("nav.group.play", ("download", "performance", "need")),
    ("nav.mods", ("mods",)),
    ("nav.help", ("help", "wiki", "issues", "how")),
    ("nav.group.project", ("changelog", "roadmap", "contribute")),
)
FOOTER = (
    ("nav.group.play", ("download", "performance", "mods", "need")),
    ("nav.help", ("help", "wiki", "issues", "how")),
    ("nav.group.project", ("changelog", "roadmap", "source", "releases", "archive")),
    ("foot.community", ("discord", "discussions", "contribute")),
)
LABELS = {
    "download": "hero.other", "help": "nav.faq", "need": "need.title", "wiki": "nav.wiki", "source": "foot.source", "releases": "foot.releases",
    "archive": "foot.archive", "github": "foot.tracker",
}
OUTSIDE = {
    "source": REPO, "releases": REPO + "/releases", "archive": ARCHIVE, "discord": DISCORD,
    "discussions": REPO + "/discussions", "github": REPO + "/issues",
}
NAMES = {"discord": "Discord", "discussions": "Discussions"}


def _link(site: Site, item: str, name: str, root: str, local: str) -> str:
    from pages import href

    if item in OUTSIDE:
        target = OUTSIDE[item]
    elif item == "wiki":
        target = root + "wiki/index.html"
    elif item == "need":
        target = local + "index.html#need"
    else:
        target = local + href(item)
    current = ' aria-current="page"' if item == name else ""
    label = NAMES.get(item) or site.t(LABELS.get(item, f"nav.{item}"))
    return f'<a href="{target}"{current}>{label}</a>'


def _languages(site: Site, name: str, root: str) -> str:
    from pages import href

    out = []
    for code, label in site.languages.items():
        folder = "" if code == "en" else code + "/"
        page = "index.html" if name in ("404", "wiki") else href(name)
        current = ' aria-current="true"' if code == site.lang else ""
        out.append(f'<a href="{root}{folder}{page}" lang="{code}" hreflang="{code}"{current}>{escape(label)}</a>')
    return "".join(out)


def header(site: Site, name: str, root: str, local: str) -> str:
    menus = []
    for label, items in MENUS:
        if len(items) == 1:
            menus.append(_link(site, items[0], name, root, local))
            continue
        here = " here" if name in items else ""
        links = "".join(_link(site, item, name, root, local) for item in items)
        menus.append(f'<details class="menu{here}" name="menu"><summary>{site.t(label)}{icon("down")}</summary><div>{links}</div></details>')
    current = escape(site.languages[site.lang])
    return f"""<header class="top">
  <a class="brand" href="{local}index.html"><img src="{root}assets/logo.svg" width="32" height="32" alt="">MKW Recomp</a>
  <button class="burger" type="button" aria-expanded="false" aria-controls="nav">{site.t("nav.menu")}</button>
  <nav id="nav">{"".join(menus)}</nav>
  <details class="lang">
    <summary aria-label="{site.t("nav.language")}: {current}">{current}</summary>
    <div>{_languages(site, name, root)}</div>
  </details>
  <a class="icon" href="{REPO}" aria-label="GitHub">{icon("github")}</a>
  <a class="icon" href="{DISCORD}" aria-label="Discord">{icon("discord")}</a>
  <a class="btn small cta" href="{local}download.html">{site.t("nav.download")}</a>
</header>"""


def footer(site: Site, name: str, root: str, local: str) -> str:
    columns = "".join(
        f'<nav aria-label="{site.t(label)}"><h2>{site.t(label)}</h2>'
        f'{"".join(_link(site, item, name, root, local) for item in items)}</nav>'
        for label, items in FOOTER
    )
    get = "".join(
        f'<a class="btn small{ghost}" href="{local}download.html">{icon(system)}<span>{site.t("hero.download_" + system)}</span></a>'
        for system, ghost in (("windows", " light"), ("linux", " ghost"))
    )
    return f"""<footer>
  <div class="stripes" aria-hidden="true"></div>
  <div class="foot">
    <div class="foot-id">
      <p class="wordmark" dir="ltr">MKW Recomp</p>
      <p>{site.released_line("hero.released")}</p>
      <p class="actions">{get}</p>
    </div>
    <div class="foot-cols">{columns}</div>
  </div>
  <div class="foot-legal">
    <div><h2>{site.t("foot.h.unofficial")}</h2><p>{site.t("foot.unofficial")}</p></div>
    <div><h2>{site.t("foot.h.licence")}</h2><p>{site.t("foot.mit")}</p><p>{site.t("foot.tux")}</p><p>{site.t("foot.by")}</p></div>
    <div><h2>{site.t("foot.h.marks")}</h2><p>{site.t("foot.gpu")}</p><p>{site.t("foot.ms")}</p></div>
  </div>
  <div class="foot-end"><a class="btn small up" href="#top">{icon("up")}<span>{site.t("foot.top")}</span></a></div>
</footer>"""
