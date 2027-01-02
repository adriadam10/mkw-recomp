"""docs/site/gen/inner.py and assets/inner.js, issues.js, site.js: help, issues, changelog, how, contribute, download.

Why: these pages hide most of what they hold until the reader asks for it, so what has to be true is that nothing is
lost (no script, an address with #id, a search) and that text from GitHub stays text. The behaviour tests run the built
page in a headless Edge or Chrome and are skipped where neither is installed, and in the CI when the site did not change.

Run: uv run --with pytest pytest tests/docs/site/gen/test_inner.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html import unescape
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import generate  # noqa: E402
import sources  # noqa: E402
from chrome import DISCORD  # noqa: E402

BROWSERS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    *filter(None, map(shutil.which, ("msedge", "chromium", "chromium-browser", "google-chrome"))),
)
BROWSER = next((b for b in BROWSERS if Path(b).is_file()), None)
# In the CI only when the site changed (ci.yml says so): a runner's first browser start took 18-37 s of the tests' 63
SITE_UNCHANGED = os.environ.get("SITE_CHANGED") == "false"
needs_browser = pytest.mark.skipif(SITE_UNCHANGED or not BROWSER,
                                   reason="the site did not change" if SITE_UNCHANGED else "no Edge or Chrome on this machine")
# GitHub's Ubuntu runners block Chromium's sandbox (AppArmor), and it aborts; these pages are our own build output
CI_FLAGS = ["--no-sandbox"] if os.environ.get("CI") and sys.platform == "linux" else []

WIKI = {
    "FAQ": "## The game\n\n### Where is my save?\n\nIn the profile folder.\n\n### How do I update?\n\nPress Update.\n\n"
           "## Platforms\n\n### Steam Deck?\n\nIt runs.\n",
    "Troubleshooting": "## GPU crashes\n\n### The card hangs\n\nThe log ends with `zebracrossing`.\n",
}
VERSIONS = [e["version"] for e in sources.changelog(ROOT)]


def anchor(version: str) -> str:
    return "v" + version.replace(".", "-")


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("inner")
    wiki = tmp / "wiki"
    wiki.mkdir()
    for name, text in WIKI.items():
        (wiki / f"{name}.md").write_text(text, encoding="utf-8")
    generate.build(tmp / "site", wiki=wiki, offline=True)
    return tmp / "site"


def read(site: Path, name: str) -> str:
    return (site / name).read_text(encoding="utf-8")


def run_page(site: Path, name: str, probe: str, fragment: str = "", before: str = "", width: int = 1440) -> dict:
    """The page in a headless browser: `before` runs ahead of its scripts, `probe` after load and fills `out`."""
    html = read(site, name).replace('<meta charset="utf-8">', f'<meta charset="utf-8"><script>{before}</script>', 1)
    script = f"""<script>addEventListener("load", () => setTimeout(async () => {{
  const out = {{}};
  const $ = (s) => document.querySelector(s), $$ = (s) => [...document.querySelectorAll(s)];
  const seen = (s) => $$(s).filter((e) => e.getClientRects().length);
  const type = (s, v) => {{ $(s).value = v; $(s).dispatchEvent(new Event("input", {{ bubbles: true }})); }};
  try {{ {probe} }} catch (error) {{ out.error = String(error); }}
  const pre = document.createElement("pre");
  pre.id = "probe-result";
  pre.textContent = JSON.stringify(out);
  document.body.append(pre);
}}, 200));</script>"""
    harness = (site / name).with_name(f"probe-{Path(name).name}")   # beside the page: its links are relative
    harness.write_text(html.replace("</body>", script + "</body>"), encoding="utf-8")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        done = subprocess.run(
            [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", *CI_FLAGS, f"--user-data-dir={profile}",
             f"--window-size={width},900", "--virtual-time-budget=5000", "--dump-dom",
             harness.as_uri() + (f"#{fragment}" if fragment else "")],
            capture_output=True, timeout=120, check=True)
    found = re.search(r'<pre id="probe-result">(.*?)</pre>', done.stdout.decode("utf-8"), re.S)
    assert found, "the probe did not run"
    out = json.loads(unescape(found[1]))
    assert "error" not in out, out["error"]
    return out


# ---- what is in the pages

FLAT = ("help.html", "issues.html", "changelog.html", "how-it-works.html", "contribute.html", "download.html",
        "mods.html", "wiki/index.html", "wiki/faq.html")


@pytest.mark.parametrize("name", FLAT)
def test_the_inner_pages_have_no_cards_plates_or_glows(site, name):
    body = read(site, name).split('<main id="main">')[1].split("</main>")[0]
    classes = {c for found in re.findall(r'class="([^"]*)"', body) for c in found.split()}
    assert not classes & {"glass", "glow", "plate", "card", "tile"}, name


def test_each_help_topic_is_listed_for_wide_screens_and_phones(site):
    page = read(site, "help.html")
    links = re.findall(r'<a class="topic-link" href="#(topic-[a-z0-9-]+)"', page)
    assert links == ["topic-faq-the-game", "topic-faq-platforms", "topic-troubleshooting-gpu-crashes"]
    assert re.findall(r'<option value="(topic-[a-z0-9-]+)"', page) == links
    assert not re.search(r'<a class="topic-link"[^>]* dir=', page), "the tick beside it follows the page's direction"
    for ident in links:
        assert f'id="{ident}"' in page
    assert page.index('id="q"') < page.index('class="topic-link"') < page.index('class="topic"')
    assert "assets/inner.css" in page and "assets/inner.js" in page


def test_every_version_keeps_its_address_and_the_newest_shows_its_summary(site):
    page = read(site, "changelog.html")
    for version in VERSIONS:
        assert page.count(f'id="{anchor(version)}"') == 1, version
    card = page.split(f'id="{anchor(VERSIONS[0])}"')[1].split("<details")[0]
    assert '<div class="summary' in card and "<p>" in card
    assert 'id="log-more"' in page


def test_the_issues_page_leads_to_github_without_javascript(site):
    page = read(site, "issues.html")
    assert re.search(rf'<noscript>.*?href="{sources.REPO}/issues".*?</noscript>', page, re.S)
    assert '<select id="issue-labels"' in page and 'id="issue-more"' in page


def test_how_it_works_is_a_story_with_the_technical_table_folded_away(site):
    page = read(site, "how-it-works.html")
    story = page.split('<ol class="story">')[1].split("</ol>")[0]
    assert story.count("<li") == 5
    versus = page.split('<table class="compare versus">')[1].split("</table>")[0]
    assert versus.count('<th scope="col">') == 2 and versus.count("<tr>") == 4
    curious = page.split('<details class="curious">')[1].split("</details>")[0]
    assert "<table" in curious and "AArch64" in curious and "SM86" in curious and "SM86" not in story


def test_contribute_has_a_row_for_each_way_and_the_pull_request_steps(site):
    page = read(site, "contribute.html")
    ways = page.split('<dl class="ways">')[1].split("</dl>")[0]
    assert ways.count("<dt>") == ways.count("<dd>") == 7
    assert DISCORD in page and f"{sources.REPO}/contribute" in page and f"{sources.REPO}/tree/main/docs/logic-hz" in page
    steps = page.split('<ol class="steps">')[1].split("</ol>")[0]
    assert steps.count("<li") == 5 and "git config core.hooksPath tools/git" in steps


def test_download_has_one_button_a_system_and_the_sums_behind_a_click(site):
    page = read(site, "download.html")
    body = page.split('<main id="main">')[1].split("</main>")[0]
    columns = body.split('<div class="system">')[1:3]
    assert len(columns) == 2
    for column in columns:
        assert column.split('<div class="system"')[0].split("</section>")[0].count('class="btn get"') == 1
    assert re.findall(r'data-suffix="([^"]+)"', body.split('<details class="sums">')[0]) == [
        "windows-x64.zip", "windows-x64-noavx2.zip", "x86_64.AppImage", "x86_64-noavx2.AppImage", "aarch64.AppImage"]
    sums = body.split('<details class="sums">')[1].split("</details>")[0]
    assert sums.count('class="file"') == sums.count('class="sha"') == sums.count("data-copy=") == 5
    assert body.count('<ol class="numbered">') == 2 and '<dl class="spec">' in body
    assert body.count(f'href="{sources.REPO}/releases"') == 1


NEWER = {"tag_name": "v99.0.0", "published_at": "2027-05-06T00:00:00Z", "assets": [
    {"name": f"mkw-recomp-99.0.0-{suffix}", "size": size * 1048576, "digest": "sha256:" + letter * 64,
     "browser_download_url": f"https://github.com/adriadam10/mkw-recomp/releases/download/v99.0.0/{suffix}"}
    for suffix, size, letter in (("windows-x64.zip", 11, "a"), ("windows-x64-noavx2.zip", 12, "b"),
                                 ("x86_64.AppImage", 13, "c"), ("x86_64-noavx2.AppImage", 14, "d"))]}


@needs_browser
def test_a_newer_release_rewrites_the_download_links_sizes_and_sums(site):
    before = (f"window.fetch = async () => new Response({json.dumps(json.dumps(NEWER))});"
              "Object.defineProperty(navigator, 'clipboard', {value: {writeText: async (t) => { window.copied = t; }}});")
    out = run_page(site, "download.html", """
      const main = $('.systems [data-suffix="windows-x64.zip"]');
      out.version = $("main [data-version]").textContent;
      out.link = main.querySelector("a.get").href.split("/").slice(-2).join("/");
      out.size = main.querySelector(".size").textContent;
      out.other = $('.systems [data-suffix="x86_64-noavx2.AppImage"] a.get').href.split("/").pop();
      const row = $('.sums [data-suffix="x86_64.AppImage"]');
      out.file = row.querySelector(".file").textContent;
      out.sum = row.querySelector("code").textContent;
      $(".sums").open = true;
      row.querySelector("button").click();
      await new Promise((done) => setTimeout(done, 50));
      out.copied = window.copied;
      out.gone = $$('[data-suffix="aarch64.AppImage"]').map((e) => e.hidden);
    """, before=before)
    assert out == {"version": "99.0.0", "link": "v99.0.0/windows-x64.zip", "size": "11 MB",
                   "other": "x86_64-noavx2.AppImage", "file": "mkw-recomp-99.0.0-x86_64.AppImage", "sum": "c" * 64,
                   "copied": "c" * 64, "gone": [True, True]}


def test_text_from_github_is_never_read_as_markup():
    script = (ROOT / "docs/site/assets/issues.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", script)


# ---- what the reader can do

@needs_browser
def test_help_shows_one_topic_and_searches_them_all(site):
    out = run_page(site, "help.html", """
      out.first = seen(".topic").map((t) => t.id);
      $$(".topic-link")[1].click();
      out.second = seen(".topic").map((t) => t.id);
      out.current = $$(".topic-link[aria-current]").map((c) => c.hash);
      out.select = $("#topic-select").value;
      type("#q", "zebracrossing");
      out.found = seen(".topic").map((t) => t.id);
      type("#q", "nothing-like-this");
      out.none = seen("#q-none").length;
      type("#q", "");
      out.back = seen(".topic").map((t) => t.id);
    """)
    assert out["first"] == ["topic-faq-the-game"]
    assert out["second"] == out["back"] == ["topic-faq-platforms"]
    assert out["current"] == ["#topic-faq-platforms"] and out["select"] == "topic-faq-platforms"
    assert out["found"] == ["topic-troubleshooting-gpu-crashes"] and out["none"] == 1


@needs_browser
def test_on_a_phone_help_picks_a_topic_from_a_select(site):
    out = run_page(site, "help.html", """
      out.list = seen(".topic-link").length;
      out.select = seen("#topic-select").length;
      $("#topic-select").value = "topic-troubleshooting-gpu-crashes";
      $("#topic-select").dispatchEvent(new Event("change"));
      out.shown = seen(".topic").map((t) => t.id);
    """, width=500)
    assert out == {"list": 0, "select": 1, "shown": ["topic-troubleshooting-gpu-crashes"]}


@needs_browser
def test_an_address_of_a_help_entry_opens_its_topic(site):
    out = run_page(site, "help.html", """
      out.shown = seen(".topic").map((t) => t.id);
      out.open = $$(".topic details[open]").map((d) => d.id);
    """, "troubleshooting-the-card-hangs")
    assert out == {"shown": ["topic-troubleshooting-gpu-crashes"], "open": ["troubleshooting-the-card-hangs"]}


@needs_browser
def test_older_releases_come_a_few_at_a_time(site):
    out = run_page(site, "changelog.html", """
      out.first = seen(".timeline > li").length;
      $("#log-more").click();
      out.more = seen(".timeline > li").length;
    """)
    assert out == {"first": 4, "more": 10}


@needs_browser
@pytest.mark.parametrize("version", [VERSIONS[0], VERSIONS[-1]])
def test_an_address_of_a_release_opens_its_notes(site, version):
    out = run_page(site, "changelog.html", f"""
      const target = document.getElementById("{anchor(version)}");
      const notes = target.tagName === "DETAILS" ? target : target.querySelector("details");
      out.open = notes.open;
      out.seen = target.getClientRects().length > 0;
    """, anchor(version))
    assert out == {"open": True, "seen": True}


ISSUES = [{"number": n, "title": "<img src=x onerror=alert(1)>" if n == 1 else f"Issue {n}", "comments": n % 3,
           "created_at": "2026-12-01T00:00:00Z", "labels": [{"name": "bug" if n <= 12 else "<b>ideas</b>"}]}
          for n in range(1, 26)]
GITHUB = f"window.fetch = async () => new Response({json.dumps(json.dumps(ISSUES))}.replaceAll('<', '\\u003c'));"


@needs_browser
def test_issues_come_ten_at_a_time_filtered_by_label(site):
    out = run_page(site, "issues.html", """
      out.first = $$("#issue-list > li").length;
      out.title = $("#issue-list .issue-title a").textContent;
      out.markup = $$("#issue-list img, #issue-list b, #issue-labels b").length;
      $("#issue-more").click();
      out.more = $$("#issue-list > li").length;
      out.options = $$("#issue-labels option").map((o) => o.value);
      $("#issue-labels").value = "bug";
      $("#issue-labels").dispatchEvent(new Event("change"));
      out.bugs = $$("#issue-list > li").length;
      $("#issue-more").click();
      out.all = $$("#issue-list > li").length;
      out.done = seen("#issue-more").length;
    """, before=GITHUB)
    assert out == {"first": 10, "title": "<img src=x onerror=alert(1)>", "markup": 0, "more": 20, "bugs": 10,
                   "options": ["", "<b>ideas</b>", "bug"], "all": 12, "done": 0}


@needs_browser
def test_when_github_does_not_answer_the_page_says_so(site):
    out = run_page(site, "issues.html", """
      out.state = $("#issue-state").textContent.trim().length > 0;
      out.fallback = seen("#issue-fallback").length;
      out.filters = seen("#issue-labels").length + seen("#issue-q").length + seen("#issue-more").length;
    """, before="window.fetch = async () => new Response('', { status: 403 });")
    assert out == {"state": True, "fallback": 1, "filters": 0}


def test_changelog_version_cannot_add_attributes(monkeypatch):
    from html.parser import HTMLParser
    import inner

    monkeypatch.setattr(Path, "read_text", lambda *args, **kwargs: '## 1" onmouseover="alert(1)\n\nNotes\n')
    entry = sources.changelog(ROOT)[0]
    class Tags(HTMLParser):
        def __init__(self):
            super().__init__()
            self.attrs = []
        def handle_starttag(self, tag, attrs):
            self.attrs.extend(attrs)
    parser = Tags()
    parser.feed(inner._older(entry))
    assert not any(name == "onmouseover" for name, _ in parser.attrs)
    assert '&quot;' in inner._anchor(entry["version"])


def _perf_row(group: str, name: str, releases: str = "", fps: str = "60") -> dict:
    return {"group": group, "name": name, "releases": releases, "reviews": "9", "problems_pct": "5", "runs": "3",
            "race_speed": "1.00", "fps_mean": fps, "fps_low1": ""}


def test_the_parts_are_split_by_release_and_say_when_their_logs_are_older(monkeypatch):
    # 25/12/2026: the first releases pulled every card's median down; the page now starts at the last three
    rows = [_perf_row("version", f"0.1.{n}") for n in (9, 10, 11, 12)]
    rows += [_perf_row("gpu", "A", "0.1.9-0.1.12", "40"), _perf_row("gpu-recent", "A", "0.1.10-0.1.12"),
             _perf_row("gpu-recent", "B", "0.1.9-0.1.11", "50"), _perf_row("gpu-release", "A", "0.1.12", "59"),
             _perf_row("cpu-recent", "C", "0.1.12")]
    monkeypatch.setattr(sources, "_tsv", lambda path: rows)
    assert sources.recent_releases(ROOT) == ["0.1.10", "0.1.11", "0.1.12"]
    parts = sources.parts(ROOT)
    assert [(c["name"], c["fps"], c.get("from")) for c in parts["gpu"]["recent"]] == [
        ("A", 60, None), ("B", 50, "0.1.9–0.1.11")]
    assert parts["gpu"]["all"][0]["fps"] == 40 and parts["gpu"]["0.1.12"][0]["fps"] == 59
    assert set(parts["gpu"]) == {"recent", "all", "0.1.12"} and parts["cpu"]["recent"][0]["name"] == "C"


def test_the_memory_of_a_run_comes_from_what_the_player_wrote():
    assert sources._gigabytes("R5 5500 and ram 32gb") == 32 and sources._gigabytes("Core i5-12450H") is None


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_nonfinite_numbers_are_invalid(value):
    assert sources._number(value) is None


def test_invalid_fragments_do_not_throw():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    for name in ("site.js", "wiki.js"):
        source = (ROOT / "docs/site/assets" / name).read_text(encoding="utf-8")
        # Exercise the real fragment decoding expression or helper without a browser.
        if name == "site.js":
            body = source.split("function openTarget() {", 1)[1].split('\n  }', 1)[0]
            script = 'const location={hash:"#%"}, document={getElementById:()=>null};\n' + '(function() {' + body + '})();'
        else:
            expression = "const headings = links.map" + source.split("const headings = links.map", 1)[1].split("\n  });", 1)[0] + "\n  });"
            script = 'const links=[{hash:"#%"}], document={getElementById:()=>null};\n' + expression
        subprocess.run([node, "-e", script], check=True, capture_output=True, text=True)
