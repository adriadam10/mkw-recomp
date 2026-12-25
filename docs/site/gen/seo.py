"""What search engines and link previews read: the head's tags, the home page's JSON-LD and the sitemap.

Why: a search for the project's name should find the site, and a shared link should show what it is.
Run through generate.py.
"""

from __future__ import annotations

import json
from html import escape, unescape
from xml.sax.saxutils import escape as xml_escape

NAME = "MKW Recomp"


def _page(path: str) -> str:
    """An index page is addressed by its folder, as in the hreflang links."""
    path = path.lstrip("/")
    if path == "index.html" or path.endswith("/index.html"):
        return path.removesuffix("index.html")
    return path


def head(*, url: str, path: str, lang: str, title: str, description: str, image: str) -> str:
    """The tags for one page at url + path. `title` and `description` may already be HTML-escaped (Site.t's are)."""
    path = _page(path)
    address = url + path
    title, description = unescape(title), unescape(description)
    values = {
        "og:url": address, "og:type": "website", "og:site_name": NAME, "og:image": image,
        "og:image:width": "1200", "og:image:height": "630", "og:image:alt": title,
    }  # fmt: skip
    tags = [f'<link rel="canonical" href="{escape(address)}">']
    tags += [f'<meta property="{key}" content="{escape(value)}">' for key, value in values.items()]
    tags.append('<meta name="twitter:card" content="summary_large_image">')
    if not path:
        data = {
            "@context": "https://schema.org", "@type": "SoftwareApplication", "name": NAME,
            "description": description, "url": address, "image": image, "inLanguage": lang,
            "applicationCategory": "GameApplication", "operatingSystem": "Windows, Linux",
            "isAccessibleForFree": True, "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        }  # fmt: skip
        # no "<" inside the script element, so no text can end it
        tags.append(
            '<script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
            + "</script>"
        )
    return "\n".join(tags)


def sitemap(url: str, paths: list[str]) -> str:
    """sitemap.xml for the given pages, each once."""
    addresses = dict.fromkeys(url + _page(path) for path in paths)
    entries = "".join(f"  <url><loc>{xml_escape(address)}</loc></url>\n" for address in addresses)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{entries}</urlset>\n'
    )
