"""The download page: a column for Windows and one for Linux, then the checksums, how to run it and what it needs.

Why: most visitors want one button; the other packages and the checksums are there without competing with it.
assets/site.js rewrites every [data-suffix] element when a newer release is out than the site was built with.

Used by pages.py, which frames what body() returns.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from icons import icon
from sources import REPO

if TYPE_CHECKING:
    from pages import Site

# (system, name, the main package, its other packages), each package with the string that names it
SYSTEMS = (
    ("windows", "Windows", ("windows-x64.zip", "dl.win"), (("windows-x64-noavx2.zip", "dl.noavx2"),)),
    ("linux", "Linux", ("x86_64.AppImage", "dl.linux"),
     (("x86_64-noavx2.AppImage", "dl.noavx2"), ("aarch64.AppImage", "dl.arm"))),
)
# every asset the site links to
PACKAGES = [suffix for _, _, main, others in SYSTEMS for suffix, _ in (main, *others)]
COMMANDS = ("chmod +x mkw-recomp-*.AppImage", "./mkw-recomp-*.AppImage")


def _size(asset: dict) -> str:
    return f'<span class="size">{round(asset["size"] / 1048576)} MB</span>'


def _system(site: Site, system: str, name: str, main: tuple[str, str], others: tuple[tuple[str, str], ...]) -> str:
    """One system's column: the button for most people, the other packages as small links."""
    button = ""
    if a := site.asset(main[0]):
        button = (f'<p class="main-get" data-suffix="{main[0]}"><a class="btn get" '
                  f'href="{escape(a["browser_download_url"])}">{site.t("hero.download_" + system)}</a> {_size(a)}</p>')
    links = "".join(
        f'<li data-suffix="{suffix}"><a class="get" href="{escape(a["browser_download_url"])}">{site.t(key)}</a> '
        f"{_size(a)}</li>"
        for suffix, key in others if (a := site.asset(suffix))
    )
    return (f'<div class="system"><h2>{icon(system)} {name}</h2><p class="system-for">{site.t(main[1])}</p>'
            f'{button}<ul class="others">{links}</ul></div>')


def _checksums(site: Site) -> str:
    rows = []
    for suffix in PACKAGES:
        a = site.asset(suffix)
        digest = (a.get("digest") or "").removeprefix("sha256:") if a else ""
        if digest:
            rows.append(f'<li data-suffix="{suffix}"><span class="file" dir="ltr">{escape(a["name"])}</span>'
                        f'<div class="sha"><code>{digest}</code><button type="button" data-copy="{digest}" '
                        f'data-done="{site.t("dl.copied")}">{site.t("dl.copy")}</button></div></li>')
    return (f'<details class="sums"><summary>{site.t("dl.sums")}{icon("down")}</summary>'
            f'<p>{site.t("dl.verify.body")}</p><ul>{"".join(rows)}</ul></details>')


def _run(site: Site) -> str:
    """The few steps of each system."""
    command = [f'<pre dir="ltr"><code>{c}</code></pre>' for c in COMMANDS]
    steps = {
        "Windows": (site.t("dl.run.win.1"), site.t("dl.run.win.2"), site.t("dl.run.pick")),
        "Linux": (site.t("dl.run.linux.1") + command[0], site.t("dl.run.linux.2") + command[1], site.t("dl.run.pick")),
    }
    return "".join(
        f'<div><h3>{name}</h3><ol class="numbered">{"".join(f"<li>{step}</li>" for step in rows)}</ol></div>'
        for name, rows in steps.items()
    )


def body(site: Site) -> str:
    columns = "".join(_system(site, *system) for system in SYSTEMS)
    needs = "".join(
        f'<div><dt>{site.t(f"dl.req.{k}")}</dt><dd>{site.t(f"dl.req.{k}.v")}</dd></div>'
        for k in ("os", "cpu", "gpu", "ram", "disk", "game")
    )
    return f"""{site.head(site.t("dl.title"), site.released_line("dl.lead"))}
<section class="band inner">
  <div class="systems">{columns}</div>
  {_checksums(site)}
</section>
<section class="band inner">
  <h2>{site.t("dl.run.title")}</h2>
  <div class="run">{_run(site)}</div>
</section>
<section class="band inner">
  <h2>{site.t("dl.req.title")}</h2>
  <dl class="spec">{needs}</dl>
  <p class="older"><a href="{REPO}/releases">{site.t("dl.older")}</a></p>
</section>
"""
