"""The Mario Kart World mods on GameBanana, as a list on the site's mods page.

Why: players look for mods before they install the program; the list links to each mod's own page on GameBanana, so
the site hosts no mod and shows no picture. Everything read is someone else's text: rows are checked one by one, and
rated or hidden submissions are left out.

Usage: uv run docs/site/gen/mods.py   reads GameBanana once and rewrites data/mods.json, the offline snapshot
(generate.py calls load(), which never writes).
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import sources

# as tools/mod/gamebanana.py: the public apiv11, Mario Kart World's game id; 50 is the largest page it gives
API = "https://gamebanana.com/apiv11/Mod/Index"
GAME = 22152
PER_PAGE = 50
MAX_PAGES = 10   # 221 mods on 23/12/2026 took 5 requests
TIMEOUT = 20
MAX_REPLY = 5 << 20
USER_AGENT = "static-site-builder/1.0"
SITE_PREFIX = "https://gamebanana.com/"
BROWSE = SITE_PREFIX + "games/22152"
FEATURED = 6   # the most liked, shown before anyone searches
STEP = 12      # matches shown at a time
# control characters and the marks that reorder text around them
UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _text(value: object, cap: int) -> str:
    return UNPRINTABLE.sub(" ", value).strip()[:cap] if isinstance(value, str) else ""


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _clean(row: object) -> dict | None:
    """A list row from the API or the snapshot, or None when it may not be shown."""
    if not isinstance(row, dict):
        return None
    name, author, category = _text(row.get("name"), 200), _text(row.get("author"), 100), _text(row.get("category"), 60)
    url, date = row.get("url"), row.get("date")
    if not name or not isinstance(url, str) or not re.fullmatch(re.escape(SITE_PREFIX) + r"[\w\-./]{1,150}", url):
        return None
    if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", date):
        return None
    if sources.GAME_FILES.search(f"{name}\n{author}\n{category}"):
        return None
    return {"name": name, "author": author, "category": category, "likes": _count(row.get("likes")),
            "views": _count(row.get("views")), "url": url, "date": date}  # fmt: skip


def _inner(record: dict, key: str) -> dict:
    value = record.get(key)
    return value if isinstance(value, dict) else {}


def _from_api(record: object) -> dict | None:
    if not isinstance(record, dict) or record.get("_sModelName") != "Mod":
        return None
    if record.get("_sInitialVisibility") != "show" or record.get("_bHasContentRatings") is not False:
        return None
    if _inner(record, "_aGame").get("_idRow") != GAME:
        return None
    added = _count(record.get("_tsDateAdded"))
    if not 0 < added < 4_102_444_800:   # 2100: a larger number is not a date
        return None
    return _clean({
        "name": record.get("_sName"), "author": _inner(record, "_aSubmitter").get("_sName"),
        "category": _inner(record, "_aRootCategory").get("_sName"), "likes": record.get("_nLikeCount"),
        "views": record.get("_nViewCount"), "url": record.get("_sProfileUrl"),
        "date": datetime.fromtimestamp(added, UTC).date().isoformat(),
    })  # fmt: skip


def _fetch() -> list[dict]:
    """Every mod GameBanana lists for the game, newest first."""
    found: dict[str, tuple[int, dict]] = {}   # by address: a new mod shifts the next page by one
    for page in range(1, MAX_PAGES + 1):
        query = {"_aFilters[Generic_Game]": GAME, "_sSort": "Generic_Newest", "_nPage": page, "_nPerpage": PER_PAGE}
        request = urllib.request.Request(
            f"{API}?{urllib.parse.urlencode(query)}", headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:
            data = json.loads(reply.read(MAX_REPLY))
        records = data.get("_aRecords") if isinstance(data, dict) else None
        if not isinstance(records, list) or not isinstance(data.get("_aMetadata"), dict):
            raise ValueError("not a list of mods")
        found |= {row["url"]: (record["_tsDateAdded"], row) for record in records if (row := _from_api(record))}
        if len(records) < PER_PAGE or page * PER_PAGE >= _count(data["_aMetadata"].get("_nRecordCount")):
            break
    return [row for _, row in sorted(found.values(), key=lambda entry: entry[0], reverse=True)]


def _snapshot(site_dir: Path) -> dict:
    try:
        data = json.loads((site_dir / "data/mods.json").read_text(encoding="utf-8"))
        rows = [row for item in data["mods"] if (row := _clean(item))]
        return {"updated": _text(data["updated"], 10), "mods": rows}
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"mods: no usable data/mods.json ({error}); the list is empty")
        return {"updated": "", "mods": []}


def load(site_dir: Path, offline: bool) -> dict:
    """{"updated", "mods"} from GameBanana; from data/mods.json when offline or GameBanana gives nothing usable."""
    if not offline:
        try:
            if found := _fetch():
                return {"updated": datetime.now(UTC).date().isoformat(), "mods": found}
            print("mods: GameBanana listed nothing; using data/mods.json")
        except (OSError, ValueError, http.client.HTTPException) as error:
            print(f"mods: GameBanana did not answer ({error}); using data/mods.json")
    return _snapshot(site_dir)


def _time(date: str) -> str:
    return f'<time datetime="{escape(date)}">{escape(date)}</time>'


def _row(mod: dict, order: int, t: Callable[..., str]) -> str:
    author, category = escape(mod["author"]), escape(mod["category"])
    return (
        f'<tr class="mod" data-order="{order}" data-find="{escape(mod["name"])} {author} {category}" '
        f'data-category="{category}" data-likes="{mod["likes"]}" data-views="{mod["views"]}">'
        f'<th scope="row"><a class="mod-name" href="{escape(mod["url"])}" rel="noopener noreferrer" dir="auto">'
        f'{escape(mod["name"])}</a></th>'
        f'<td class="mod-category"><bdi>{category}</bdi></td><td class="mod-author"><bdi>{author}</bdi></td>'
        f'<td class="num" data-label="{t("mods.col.likes")}">{mod["likes"]}</td>'
        f'<td class="num" data-label="{t("mods.col.views")}">{mod["views"]}</td></tr>'
    )


def section(data: dict, t: Callable[..., str]) -> str:
    """The searchable list: all rows are in the HTML, most liked first; mods.js chooses which of them show."""
    mods = data["mods"]
    browse = f'<a href="{BROWSE}">{t("mods.browse")}</a>'
    title = t("mods.list.title")
    if not mods:
        return f'<section class="band inner modlist"><h2>{title}</h2><p>{t("mods.empty")}</p><p>{browse}</p></section>\n'
    categories = "".join(
        f'<option value="{escape(c)}">{escape(c)}</option>' for c in sorted({m["category"] for m in mods} - {""})
    )
    sorts = "".join(f'<option value="{key}">{t(f"mods.sort.{key}")}</option>' for key in ("likes", "new", "views"))
    updated = t("mods.updated").replace("{d}", _time(data["updated"]))
    featured = t("mods.featured", n=min(FEATURED, len(mods)), total=len(mods))
    # sorted() is stable, so equal likes stay newest first; data-order keeps the newest order for the "new" sort
    liked = sorted(enumerate(mods), key=lambda entry: -entry[1]["likes"])
    rows = "".join(_row(mod, order, t) for order, mod in liked)
    heads = "".join(
        f'<th scope="col"{kind}>{t(key)}</th>'
        for key, kind in (("mods.col.name", ""), ("mods.category", ""), ("mods.col.author", ""),
                          ("mods.col.likes", ' class="num"'), ("mods.col.views", ' class="num"'))
    )
    search = t("mods.search")
    return f"""<section class="band inner modlist" data-mods data-featured="{FEATURED}" data-step="{STEP}">
  <h2 class="sr-only">{title}</h2>
  <div class="mods-bar">
    <input type="search" data-q autocomplete="off" aria-label="{search}" placeholder="{search}">
    <select data-sort aria-label="{t("mods.sort")}">{sorts}</select>
    <select data-category aria-label="{t("mods.category")}"><option value="">{t("mods.category.all")}</option>{categories}</select>
    <p class="hint" role="status" data-count data-featured-template="{t("mods.featured")}" data-template="{t("mods.found")}">{featured}</p>
  </div>
  <p data-none hidden>{t("mods.none")}</p>
  <table class="mod-table"><thead><tr>{heads}</tr></thead><tbody class="mod-rows">{rows}</tbody></table>
  <p class="mods-more"><button type="button" class="btn ghost small" data-more hidden>{t("mods.more")}</button></p>
  <p class="hint mods-source"><span>{updated}</span> {browse}</p>
</section>
"""


def body(site) -> str:
    """The whole mods page: the list to search first, then how to get a mod and what one can change."""
    t = site.t
    steps = "".join(f"<li>{t(f'mods.step.{k}')}</li>" for k in ("open", "pick", "play"))
    guides = {
        "plugin": f' <a href="{sources.WIKI}/Writing-a-plugin">{t("mods.write")}</a>',
        "theme": f' <a href="{sources.REPO}/tree/main/docs/themes">{t("mods.theme_guide")}</a>',
    }
    kinds = "".join(
        f'<div><dt>{t(f"mods.kinds.{k}")}</dt><dd>{t(f"mods.kinds.{k}.v")}{guides.get(k, "")}</dd></div>'
        for k in ("files", "code", "plugin", "theme")
    )
    return f"""{site.head(t("mods.title"), t("mods.lead"))}
{section(site.data["mods"], t)}<div class="band inner mods-about">
  <section>
    <h2>{t("mods.get.title")}</h2>
    <ol class="numbered mods-steps">{steps}</ol>
    <p class="warn-line">{t("mods.warn")}</p>
  </section>
  <section>
    <h2>{t("mods.kinds.title")}</h2>
    <dl class="kinds">{kinds}</dl>
  </section>
</div>
"""


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "data/mods.json"
    found = _fetch()
    if not found:
        raise SystemExit("mods: GameBanana listed nothing; data/mods.json is unchanged")
    data = {"updated": datetime.now(UTC).date().isoformat(), "mods": found}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"mods: {len(found)} mods in {path}")


if __name__ == "__main__":
    main()
