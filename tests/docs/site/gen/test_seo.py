"""docs/site/gen/seo.py: the head's search and link-preview tags, the home page's JSON-LD and the sitemap."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import seo  # noqa: E402

URL = "https://example.github.io/site/"
IMAGE = URL + "assets/share.png"


def head(path: str, **changes) -> str:
    values = {"url": URL, "path": path, "lang": "en", "title": "Title", "description": "Words", "image": IMAGE}
    return seo.head(**(values | changes))


def data_of(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])


def test_every_page_has_canonical_and_preview_tags():
    html = head("download.html")
    assert f'<link rel="canonical" href="{URL}download.html">' in html
    for name, value in [("og:url", URL + "download.html"), ("og:type", "website"), ("og:site_name", "MKW Recomp"),
                        ("og:image", IMAGE), ("og:image:width", "1200"), ("og:image:height", "630")]:  # fmt: skip
        assert f'<meta property="{name}" content="{value}">' in html
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    assert "ld+json" not in html and 'property="og:title"' not in html


def test_the_home_page_says_what_the_program_is():
    data = data_of(head(""))
    assert data["@type"] == "SoftwareApplication" and data["operatingSystem"] == "Windows, Linux"
    assert data["offers"]["price"] == "0" and data["url"] == URL
    assert not {"aggregateRating", "review", "author", "publisher"} & set(data)
    assert "Nintendo" not in json.dumps(data)
    assert data_of(head("index.html")) == data
    assert "ld+json" not in head("de/")


def test_text_can_neither_leave_its_attribute_nor_its_script():
    html = head("", title='a"><x>', description="</script><script>1</script> &amp; &#x27;q&#x27;")
    assert "<x>" not in html and html.count("<script") == 1 and html.count("</script>") == 1
    assert data_of(html)["description"] == "</script><script>1</script> & 'q'"   # escaped text is not escaped twice


def test_the_sitemap_lists_each_address_once():
    xml = seo.sitemap(URL, ["", "index.html", "download.html", "de/index.html", "a&b.html"])
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    found = [e.text for e in ElementTree.fromstring(xml.encode()).iter() if e.tag.endswith("}loc")]
    assert found == [URL, URL + "download.html", URL + "de/", URL + "a&b.html"]
