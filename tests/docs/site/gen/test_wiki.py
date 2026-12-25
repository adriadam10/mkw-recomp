"""docs/site/gen/wiki.py: the wiki as pages of the site, without anything on game files, links and anchors intact."""

from __future__ import annotations

import json
import re
import sys
from html import escape
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import generate  # noqa: E402
import sources  # noqa: E402
import wiki  # noqa: E402
from test_inner import WIKI, needs_browser, run_page  # noqa: E402

FILES = {
    "Home.md": (
        "Start with [the answers](FAQ) or [setup](Installation).\n\n"
        "## Where\n\n[Play over LAN](LAN-play#two-pcs), [plugins](Writing-a-plugin), [zadig](https://zadig.akeo.ie/).\n"
    ),
    "FAQ.md": (
        "## The game\n\n### Is <b>it</b> safe?\n\n<script>alert(1)</script> See [below](#main), #12.\n\n"
        "### Where from?\n\nDump your cartridge.\n\n#### A step\n\nThen press the button.\n\n"
        "### Entities\n\nHow to d&#117;mp it.\n\n"
        "### Emphasis\n\nHow to d*ump* it.\n\n"
        "## Main\n\nSee [again](#is-bitb-safe) and [LAN](LAN-play#two-pcs) and [gone](#where-from) "
        "and [setup](Installation#first).\n"
    ),
    "Installation.md": "## First setup\n\nChoose your dump.\n\n## Requirements\n\n",
    "LAN-play.md": "## Two PCs\n\nSame network. [Back](Home).\n\n## Two PCs\n\nAgain.\n\n## Empty\n",
    "_Sidebar.md": "[Home](Home)\n",
    "Secret.md": "## Not listed\n\nText.\n",
}


def t(key: str, **values) -> str:
    return escape(" ".join([key, *map(str, values.values())]))


@pytest.fixture
def pages(tmp_path):
    for name, text in FILES.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return wiki.pages(tmp_path)


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("wikisite")
    folder = tmp / "wiki"
    folder.mkdir()
    for name, text in (WIKI | {"LAN-play": "## Two PCs\n\nSame network.\n"}).items():
        (folder / f"{name}.md").write_text(text, encoding="utf-8")
    generate.build(tmp / "site", wiki=folder, offline=True)
    return tmp / "site"


def ids(html: str) -> list[str]:
    return re.findall(r'\sid="([^"]*)"', html)


def test_wiki_links_require_https():
    html = sources.render("[insecure](http://github.com/example) [secure](https://github.com/example)", sources.WIKI)
    assert 'href="http://github.com/example"' not in html
    assert 'href="https://github.com/example"' in html
    assert "insecure" in html


def test_only_listed_pages_with_something_left_are_published(pages):
    assert [p["slug"] for p in pages] == ["home", "lan-play", "faq"]
    assert set(pages[0]) == {"slug", "title", "html", "headings", "partial", "text"}


def test_nothing_on_game_files_is_published(pages):
    everything = "".join(p["html"] + p["text"] + str(p["headings"]) for p in pages)
    assert not sources.GAME_FILES.search(everything)
    for gone in ("cartridge", "A step", "Entities", "Emphasis"):
        assert gone not in everything
    assert "Is &lt;b&gt;it&lt;/b&gt; safe?" in everything


def test_wiki_text_stays_inert_and_hosts_stay_limited(pages):
    home, faq = pages[0]["html"], pages[2]["html"]
    assert "<script>" not in faq and "&lt;script&gt;" in faq
    assert "zadig.</p>" in home and "zadig.akeo.ie" not in home


def test_links_between_pages_are_local_and_dropped_ones_go_to_github(pages):
    home, lan, faq = (p["html"] for p in pages)
    assert 'href="faq.html"' in home and 'href="lan-play.html#two-pcs"' in home
    assert f'href="{sources.WIKI}/Installation"' in home
    assert f'href="{sources.WIKI}/Writing-a-plugin"' in home
    assert 'href="index.html"' in lan
    assert 'href="#is-bitb-safe"' in faq
    assert f'href="{sources.WIKI}/FAQ#where-from"' in faq
    assert f'href="{sources.WIKI}/Installation#first"' in faq
    assert f'href="{sources.REPO}/issues/12"' in faq


def test_heading_ids_are_unique_and_in_page_anchors_follow_them(pages):
    lan, faq = pages[1], pages[2]
    assert [i for i, _ in lan["headings"]] == ["two-pcs", "two-pcs-1"]
    assert [title for _, title in lan["headings"]] == ["Two PCs", "Two PCs"]
    assert "main" not in ids(faq["html"]), "the page frame already has id=main"
    renamed = dict((title, ident) for ident, title in faq["headings"])["Main"]
    assert f'href="#{renamed}"' in faq["html"]
    for page in pages:
        found = ids(page["html"])
        assert len(found) == len(set(found))
        assert set(re.findall(r'href="#([^"]+)"', page["html"])) <= set(found)


def test_a_page_with_a_section_left_out_says_where_the_rest_is(pages):
    faq, lan = pages[2], pages[1]
    assert faq["partial"] and not lan["partial"]
    assert f'href="{sources.WIKI}/FAQ">wiki.partial</a>' in wiki.body(faq, pages, t)
    assert "wiki.partial" not in wiki.body(lan, pages, t)


def test_no_wiki_gives_no_pages(tmp_path):
    assert wiki.pages(None) == []
    assert wiki.pages(tmp_path / "missing") == []
    (tmp_path / "Installation.md").write_text("## Setup\n\nDump it.\n", encoding="utf-8")
    assert wiki.pages(tmp_path) == []


def index_of(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/json" id="wiki-index">(.*?)</script>', html, re.S)[1])


def test_an_article_has_the_sidebar_breadcrumbs_title_edit_link_and_contents(pages):
    html = wiki.body(pages[2], pages, t)
    assert '<article class="wiki-article prose" lang="en" dir="ltr">' in html
    side = html.split('<aside class="wiki-side"')[1].split("</aside>")[0]
    assert side.index('type="search"') < side.index("wiki.group.play") < side.index("wiki.group.help")
    assert 'href="lan-play.html"' in side and 'href="faq.html" aria-current="page"' in side
    assert "wiki.group.start" not in side, "a group with no published page is not named"
    title = html.split('<header class="wiki-title">')[1].split("</header>")[0]
    assert re.search(r'class="crumbs".*href="index.html".*wiki.group.help', title, re.S)
    assert re.search(r"<h1>FAQ</h1>\s*<a [^>]*href=\"" + re.escape(f"{sources.WIKI}/FAQ/_edit"), title)
    toc = html.split('<details class="wiki-toc"')[1].split("</details>")[0]
    assert "wiki.toc" in toc and 'href="#the-game"' in toc
    assert html.index('class="wiki-toc"') < html.index("<article")
    assert 'class="wiki-open"' in html and 'aria-controls="wiki-side"' in html
    assert "glass" not in html and "glow" not in html
    assert len(ids(html)) == len(set(ids(html)))


def test_previous_and_next_follow_the_sidebar(pages):
    lan, faq = (wiki.body(p, pages, t).split('<nav class="wiki-pager"')[1].split("</nav>")[0] for p in pages[1:])
    assert 'class="next" href="faq.html"' in lan and 'class="prev"' not in lan
    assert 'class="prev" href="lan-play.html"' in faq and 'class="next"' not in faq


def test_the_home_body_is_a_grouped_list_with_a_line_a_page(pages):
    html = wiki.body(pages[0], pages, t)
    assert "wiki.title" in html and "wiki-cards" not in html
    listed = html.split('<div class="wiki-index">')[1].split("</div>")[0]
    assert listed.count('href="faq.html"') == 1 and "wiki.about.faq" in listed and "wiki.about.lan-play" in listed
    assert listed.index("wiki.group.play") < listed.index("wiki.group.help")
    assert f'href="{sources.WIKI}/Home/_edit"' in html and 'id="wiki-q"' in html
    assert wiki.filename("home") == "index.html" and wiki.filename("faq") == "faq.html"


def test_every_published_page_has_a_group_and_a_line_about_it():
    english = json.loads((ROOT / "docs/site/i18n/en.json").read_text(encoding="utf-8"))
    for stem, _ in wiki.ALLOWED[1:]:
        ident = sources.slug(stem)
        assert ident in wiki.GROUP_OF and english[f"wiki.about.{ident}"]
        assert english[f"wiki.group.{wiki.GROUP_OF[ident]}"]


def test_the_search_index_holds_the_text_of_every_section_and_stays_inside_its_script(pages):
    html = wiki.body(pages[1], pages, t)
    found = index_of(html)
    assert set(found["pages"]) == {"lan-play", "faq"}
    assert ["lan-play", "two-pcs-1", "Two PCs", "Again."] in found["sections"]
    assert any(slug == "faq" and "<script>alert(1)</script>" in text for slug, _, _, text in found["sections"])
    assert html.count("</script>") == 1
    assert not sources.GAME_FILES.search(json.dumps(found))


@needs_browser
def test_the_search_shows_which_page_holds_the_words(site):
    out = run_page(site, "wiki/lan-play.html", """
      type("#wiki-q", "profile folder");
      out.hits = seen("#wiki-results a").map((a) => a.getAttribute("href"));
      out.title = $("#wiki-results b").textContent;
      out.marked = $$("#wiki-results mark").map((m) => m.textContent.toLowerCase());
      out.nav = seen(".wiki-nav a").length;
      type("#wiki-q", "nothing-like-this");
      out.none = seen(".wiki-none").length;
      type("#wiki-q", "");
      out.back = seen("#wiki-results a").length === 0 && seen(".wiki-nav a").length > 0;
    """)
    assert out == {"hits": ["faq.html#where-is-my-save"], "title": "FAQ", "marked": ["profile", "folder"],
                   "nav": 0, "none": 1, "back": True}


@needs_browser
def test_the_contents_mark_the_heading_being_read(site):
    out = run_page(site, "wiki/faq.html", """
      const marked = () => $$(".wiki-toc [aria-current]").map((a) => a.hash);
      document.body.style.paddingBottom = "3000px";
      out.first = marked();
      // a headless dump draws no frames, so the scroll is made at once and its event by hand
      scrollTo({ top: $("#steam-deck").offsetTop, behavior: "instant" });
      dispatchEvent(new Event("scroll"));
      out.then = marked();
    """)
    assert out == {"first": ["#the-game"], "then": ["#steam-deck"]}


@needs_browser
def test_on_a_phone_the_pages_open_from_one_button(site):
    out = run_page(site, "wiki/faq.html", """
      out.closed = seen(".wiki-nav a").length;
      $(".wiki-open").click();
      out.open = seen(".wiki-nav a").length > 0;
      out.said = $(".wiki-open").getAttribute("aria-expanded");
    """, width=500)
    assert out == {"closed": 0, "open": True, "said": "true"}


def test_the_projects_own_wiki_says_nothing_on_game_files():
    clone = ROOT / "build/wiki"
    if not clone.is_dir():
        pytest.skip("no wiki clone")
    found = wiki.pages(clone)
    assert found and found[0]["slug"] == "home"
    for page in found:
        assert not sources.GAME_FILES.search(wiki.body(page, found, t)), page["slug"]


SECRET = "## The game\n\n### Secret\n\nfrom-outside-the-wiki\n"


def published(folder: Path) -> str:
    entries = [e["html"] for g in sources.wiki_entries(folder, "FAQ") for e in g["entries"]]
    return "".join(entries + [p["html"] for p in wiki.pages(folder)])


def test_a_wiki_file_that_is_a_link_is_not_read(tmp_path, monkeypatch):
    # anyone who can edit the wiki can commit a symlink, and the workflow's clone would follow it
    (tmp_path / "FAQ.md").write_text(SECRET, encoding="utf-8")
    assert "from-outside-the-wiki" in published(tmp_path)
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "FAQ.md")
    assert "from-outside-the-wiki" not in published(tmp_path)


def test_a_real_link_out_of_the_wiki_is_not_read(tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text(SECRET, encoding="utf-8")
    folder = tmp_path / "wiki"
    folder.mkdir()
    try:
        (folder / "FAQ.md").symlink_to(outside)
    except OSError:
        pytest.skip("this system does not let the test make a symlink")
    assert "from-outside-the-wiki" not in published(folder)
