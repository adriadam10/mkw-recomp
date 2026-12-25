"""The home page: the downloads, the launcher, what PC adds, speed by graphics card, what is needed and where to ask.

Kept apart from pages.py because it is the one page with sections of its own. Text comes from i18n through `site.t`.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from icons import icon
from sources import REPO, WIKI

if TYPE_CHECKING:
    from pages import Site

VENDORS = {
    "NVIDIA": ("RTX", "GTX", "GT ", "Quadro", "MX", "TITAN"),
    "AMD": ("RX", "Radeon", "Steam Deck", "Vega", "R9", "R7"),
    "Intel": ("Intel", "Arc", "Iris", "UHD"),
}
ROWS = 8          # rows the chart shows without scrolling
QUESTIONS = 6     # wiki questions opened from the home page
# the figure of each thing PC adds; figures are the same in every language
PERKS = (("display", "2880p"), ("wide", "48:9"), ("upscaling", "DLSS"), ("play", "4P"),
         ("controls", "Gyro"), ("mods", "200cc"), ("extras", "Turbo"), ("languages", "25"))


def vendor(name: str) -> str:
    return next((v for v, starts in VENDORS.items() if name.startswith(starts)), "")


def hero(site: Site, packages: dict) -> str:
    buttons = []
    for system, suffix in (("windows", "windows-x64.zip"), ("linux", "x86_64.AppImage")):
        found = packages.get(suffix)
        url = escape(found["url"]) if found else "download.html"
        size = f'{round(found["size"] / 1048576)} MB' if found else ""
        ghost = "" if system == "windows" else " ghost"
        buttons.append(f'<div data-get="{system}"><a class="btn big{ghost}" href="{url}">{icon(system)}'
                       f'<span>{site.t("hero.download_" + system)}</span></a><span class="size">{size}</span></div>')
    return f"""<section class="hero">
  <div class="floor" aria-hidden="true"></div>
  <div class="hero-in">
    <h1>MKW <span>Recomp</span></h1>
    <p class="lead">{site.t("hero.lead")}</p>
    <div class="get">{"".join(buttons)}</div>
    <p class="fine"><span>{site.released_line("hero.released")}</span><a href="download.html">{site.t("hero.other")}</a></p>
    <p class="fine plain">{site.t("hero.own")}</p>
  </div>
  <a class="cue" href="#launcher"><span>{site.t("hero.more")}</span>{icon("down")}</a>
</section>
<div class="stripes" aria-hidden="true"></div>"""


def launcher(site: Site, shots: list[str], version: str) -> str:
    tabs, screens = [], []
    for i, name in enumerate(shots):
        on = "true" if i == 0 else "false"
        tabs.append(f'<button type="button" role="tab" id="tab-{name}" aria-controls="screen-{name}" aria-selected="{on}">'
                    f'<b>{site.t("tour." + name)}</b></button>')
        screens.append(f'<a id="screen-{name}" role="tabpanel" aria-labelledby="tab-{name}" data-zoom '
                       f'data-about="{site.t(f"tour.{name}.v")}" href="{site.root}shots/{site.lang}-{name}.webp">'
                       f'{site.shot(name, lazy=i > 0)}</a>')
    return f"""<section class="band launcher" id="launcher">
  <div class="sec" data-rise><h2>{site.t("tour.title")}</h2></div>
  <div class="tabs" role="tablist">{"".join(tabs)}</div>
  <div class="screens">{"".join(screens)}</div>
  <p class="about" id="about" aria-live="polite">{site.t(f"tour.{shots[0]}.v")}</p>
  <dialog id="zoom" aria-label="{site.t("tour.title")}"><div class="zoom-bar"><button type="button" class="btn small">{site.t("tour.close")} <span aria-hidden="true">&#10005;</span></button></div><img alt=""></dialog>
</section>"""


def perks(site: Site) -> str:
    items = "".join(
        f'<li data-rise style="--i:{i % 4}"><b class="fig" dir="ltr">{figure}</b>'
        f'<h3>{site.t(f"adds.{key}")}</h3><p>{site.t(f"adds.{key}.v")}</p></li>'
        for i, (key, figure) in enumerate(PERKS)
    )
    return f"""<section class="band alt" id="features">
  <div class="sec" data-rise><h2>{site.t("adds.title")}</h2></div>
  <ul class="perks">{items}</ul>
</section>"""


def _row(name: str, fps: float, low: float | None, facts: dict, note: str = "", single: bool = False) -> str:
    attrs = "".join(f' data-{k}="{escape(str(v))}"' for k, v in facts.items() if v is not None)
    mark = f'<b style="inset-inline-start:{min(low, 60) / 60:.1%}"></b>' if low is not None else ""
    tag = f"<small>{note}</small>" if note else ""
    low_attr = f' data-low="{low:g}"' if low is not None else ""
    return (f'<button type="button" class="row{" single" if single else ""}" aria-pressed="false" data-name="{escape(name)}" '
            f'data-fps="{fps:g}"{low_attr}{attrs}><span class="name">{escape(name)}{tag}</span>'
            f'<span class="track"><i style="--f:{min(fps / 60, 1):.3f}"></i>{mark}</span><span class="value">{fps:g}</span></button>')


def vendor_rows(site: Site, maker: str) -> tuple[str, int]:
    """The maker's cards fastest first; a maker with too few of them is filled up with single runs, marked so."""
    cards = sorted((c for c in site.data["cards"] if vendor(c["name"]) == maker and c["fps"] is not None),
                   key=lambda c: (-c["fps"], -(c["low"] or 0), c["name"]))
    rows = [_row(c["name"], c["fps"], c["low"],
                 {"speed": c["speed"], "problems": c["problems"], "logs": c["logs"], "reviews": c["reviews"],
                  "run-version": c.get("from")}, c.get("from", ""))
            for c in cards]
    singles = [r for r in site.data["runs"] if vendor(r["gpu"]) == maker and r["fps"] is not None]
    for r in singles[: max(0, ROWS - len(cards))]:
        rows.append(_row(r["gpu"], r["fps"], r["low"],
                         {"speed": r["speed"], "run-version": r["version"], "res": r["lines"] or None, "cpu": r["cpu"] or None},
                         site.t("run.single"), single=True))
    return "".join(rows), len(cards)


def speed(site: Site) -> str:
    tabs, groups = [], []
    for i, maker in enumerate(VENDORS):
        rows, count = vendor_rows(site, maker)
        on = "true" if i == 0 else "false"
        tabs.append(f'<button type="button" role="tab" id="v-{maker}" aria-controls="rows-{maker}" aria-selected="{on}">'
                    f'<b>{maker}</b><span>{site.t("run.count", n=count)}</span></button>')
        few = f'<p class="note-i">{site.t("run.few")}</p>' if count < ROWS else ""
        groups.append(f'<div class="rows" id="rows-{maker}" role="tabpanel" aria-labelledby="v-{maker}" tabindex="0">'
                      f"<h3>{maker}</h3>{rows}{few}</div>")
    facts = "".join(f'<div data-fact="{key}"><dt>{site.t(label)}</dt><dd></dd></div>'
                    for key, label in (("speed", "run.speed"), ("res", "perf.res"), ("version", "perf.version")))
    first, last = site.data["recent"][0], site.data["recent"][-1]
    return f"""<section class="band" id="speed">
  <div class="sec" data-rise><h2>{site.t("run.title")}</h2><p>{site.t("run.lead")}</p></div>
  <div class="speed" data-rise>
    <div>
      <div class="vendors" role="tablist">{"".join(tabs)}</div>
      <p class="legend"><span class="key-avg"></span>{site.t("run.fps")}<span class="key-low"></span>{site.t("perf.low")}</p>
      <div class="chart" dir="ltr">{"".join(groups)}</div>
      <p class="note-i">{site.t("run.note", a=first, b=last)}</p>
      <p><a href="performance.html">{site.t("run.all")}</a></p>
    </div>
    <aside class="detail glass" aria-live="polite" hidden>
      <h3></h3>
      <p class="big"><span><output class="fps"></output><small>{site.t("run.fps")}</small></span><span><output class="low"></output><small>{site.t("perf.low")}</small></span></p>
      <dl>{facts}</dl><p class="note-i">{site.t("run.full")}</p>
    </aside>
  </div>
</section>"""


def frames(site: Site) -> str:
    """What upscaling and frame generation add on top of the game's own frames (README.md, docs/project/upscaling.md)."""
    picks = "".join(
        f'<button type="button" data-times="{n}" aria-pressed="{"true" if n == 2 else "false"}">{label}</button>'
        for n, label in ((1, site.t("fg.off")), (2, "2x"), (3, "3x"), (4, "4x"))
    )
    facts = "".join(
        f'<li data-rise style="--i:{i}"><h3>{site.t(f"fg.{key}")}</h3><p dir="ltr">'
        f'{"".join(f"<span>{name}</span>" for name in names)}</p></li>'
        for i, (key, names) in enumerate((
            ("up", ("DLSS", "FSR 3.1", "FSR 4")),
            ("gen", ("DLSS", "FSR 3.1", site.t("fg.own"))),
            ("delay", ("Reflex", "Anti-Lag 2")),
        ))
    )
    return f"""<section class="band alt" id="frames">
  <div class="sec" data-rise><h2>{site.t("fg.title")}</h2><p>{site.t("fg.body")}</p></div>
  <div class="fg">
    <div class="fg-picks" role="group" aria-label="{site.t("fg.gen")}">{picks}</div>
    <p class="fg-number" dir="ltr"><span>60</span><b aria-hidden="true">&#8594;</b><output>120</output></p>
    <p class="fg-unit">{site.t("fg.shown")}</p>
    <div class="fg-strip" dir="ltr" aria-hidden="true"></div>
    <p class="fg-key"><span class="real"></span>{site.t("fg.real")}<span class="made"></span>{site.t("fg.made")}</p>
  </div>
  <ul class="fg-facts">{facts}</ul>
  <p class="note-i">{site.t("fg.note")}</p>
</section>"""


def needs(site: Site) -> str:
    rows = "".join(
        f'<li style="--i:{i}"><span class="tick">{icon("check")}</span><h3>{site.t(f"dl.req.{k}")}</h3>'
        f'<p>{site.t(f"dl.req.{k}.v")}</p></li>'
        for i, k in enumerate(("os", "cpu", "gpu", "ram", "disk", "game"))
    )
    steps = "".join(f'<li data-rise style="--i:{i}"><h3>{site.t(f"steps.{i}")}</h3><p>{site.t(f"steps.{i}.v")}</p></li>'
                    for i in (1, 2, 3))
    return f"""<section class="band chequer" id="need">
  <div class="sec" data-rise><h2>{site.t("need.title")}</h2><p>{site.t("need.sub")}</p></div>
  <ul class="check" data-rise>{rows}</ul>
  <div class="sec second" data-rise><h2>{site.t("steps.title")}</h2></div>
  <ol class="steps">{steps}</ol>
  <p><a href="{WIKI}/Installation">{site.t("steps.guide")}</a></p>
</section>"""


def questions(site: Site) -> str:
    entries = [e for group in site.data["faq"] for e in group["entries"]][:QUESTIONS]
    faq = "".join(f'<details><summary lang="en" dir="ltr">{e["title"]}{icon("down")}</summary>'
                  f'<div class="prose" lang="en" dir="ltr">{e["html"]}</div></details>' for e in entries)
    return f"""<section class="band alt" id="questions">
  <div class="sec" data-rise><h2>{site.t("qa.title")}</h2></div>
  <div class="folds">
    <details><summary>{site.t("safe.title")}{icon("down")}</summary><div class="prose"><p>{site.t("safe.body")}</p>
      <p><a href="{REPO}/releases">github.com/adriadam10/mkw-recomp/releases</a></p></div></details>
    {faq}
  </div>
  <p class="folds-more"><a class="btn small ghost" href="help.html">{site.t("qa.more")}</a></p>
</section>"""


def community(site: Site, discord: str) -> str:
    return f"""<section class="band">
  <div class="join" data-rise>
    <div><h2>{site.t("cta.title")}</h2><p>{site.t("cta.body")}</p></div>
    <p class="actions"><a class="btn big light" href="{discord}">{icon("discord")}<span>{site.t("cta.discord")}</span></a>
    <a class="btn big ghost" href="{REPO}/issues/new/choose">{icon("github")}<span>{site.t("cta.issue")}</span></a></p>
  </div>
</section>"""
