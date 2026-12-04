"""GameBanana's Mario Kart World mods and sounds for the start screen's Mods page: list, search, a submission's page
and its download.

Why: players find MKW mods on GameBanana (game 22152); the launcher lists and installs them from there at the player's
request, so this project hosts no mod and no game file (the mods are their authors', under their own licenses).
GameBanana keeps sound replacements (music, voices) apart from mods, as its "Sounds" section, with an audio preview
instead of pictures; they ship in the same romfs/ layout, so import.py installs them as it does a mod.
It uses GameBanana's public apiv11 (no key), with a User-Agent of ours, answers cached for 10 minutes and at most 60
requests a minute. A download comes only from gamebanana.com, only a file of that submission that GameBanana's scan
calls clean, and its MD5 is checked.

Usage: gamebanana.py --cache DIR [--kind mod|sound|all] browse [--page N] [--sort downloads|new|likes]
       gamebanana.py --cache DIR [--kind mod|sound|all] search QUERY [--page N]
       gamebanana.py --cache DIR [--kind mod|sound] info MOD_ID
       gamebanana.py --cache DIR [--kind mod|sound] download MOD_ID FILE_ID DEST_DIR
       gamebanana.py --cache DIR images URL...      preview pictures into DIR/img (only images.gamebanana.com)
       gamebanana.py --cache DIR audio URL          a sound's audio preview into DIR/audio (only
                                                    files.gamebanana.com/preview/sounds/)
  --kind: GameBanana's section, mod (the default: its Mods) or sound (its Sounds); MOD_ID is that section's id.
         all (lists only): both as one pool, in the order asked and paged as one list (GameBanana's lists carry no
         download count: views stand in for it, and a search's relevance; each section keeps its own order).
  Lines on stdout, one event each, tab-separated (fields hold no tab; a text's line breaks are written \\n):
    mod ID NAME AUTHOR LIKES VIEWS CATEGORY URL THUMB VIS RATED   a list or search row (VIS: show, warn or hide,
                           the content rating's visibility; RATED: 1 when GameBanana marks the mod)
    sound ID NAME AUTHOR LIKES VIEWS CATEGORY URL THUMB VIS RATED AUDIO   a sound's row, the same fields and its audio
                           preview (AUDIO, left out when there is none)
    page N TOTAL           after the rows: this page and how many mods the query has (with all: mods and sounds)
    info ID NAME AUTHOR LICENSE URL VERSION VIS RATINGS   a mod's page, then its
    text TEXT              description (plain text) and one line per file:
    file ID NAME SIZE SCAN NOTE
    image URL FULL         its preview pictures (the authors' own screenshots, shown from GameBanana): 530 pixels
                           wide, and the original size for the enlarged view
    audio URL              a sound's audio preview (MP3 or Ogg Vorbis, all GameBanana takes; sounds have no pictures)
    image URL PATH         from images: a picture now in the local cache
    audio URL PATH         from audio: the preview now in the local cache
    progress <done> <size> while downloading
    done <path>            the downloaded file; beside it <file>.gamebanana.json, what GameBanana says of the mod,
                           and <file>.gamebanana.<ext>, its first picture (keep_meta: import.py takes them)
    error <code> <detail>  codes: net, notfound, unsafe, md5, usage
  Exit 0 done, 1 failed.
"""

import argparse
import hashlib
import heapq
import html
import itertools
import http.client
import json
import os
import queue
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

GAME = 22152  # Mario Kart World on GameBanana
API = "https://gamebanana.com/apiv11"
USER_AGENT = "mkw-recomp (+https://github.com/adriadam10/mkw-recomp)"
TTL, PER_MINUTE, PER_PAGE = 600, 60, 20
SORTS = {"downloads": "Generic_MostDownloaded", "new": "Generic_Newest", "likes": "Generic_MostLiked"}
# The field two sections' lists are merged by, for each order (--kind all): Index records have no download count
MERGE_BY = {"downloads": "_nViewCount", "new": "_tsDateAdded", "likes": "_nLikeCount"}
POOL_FETCH = 50  # GameBanana's largest page: what --kind all asks each section for, as few requests as it can
# GameBanana's sections: the apiv11 model and the site's folder of a submission's page
MODEL = {"mod": "Mod", "sound": "Sound"}
SECTION = {"mod": "mods", "sound": "sounds"}
# A sound's preview: GameBanana takes only MP3 and Ogg Vorbis for it; the ones seen are 0.3-3 MB
AUDIO_HOST, AUDIO_PATH, AUDIO_EXT, AUDIO_MAX = "files.gamebanana.com", "/preview/sounds/", (".mp3", ".ogg"), 8 << 20


def _race_create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
    """socket.create_connection with every resolved address at once, staggered (Happy Eyeballs): CPython tries them
    one after another with the full timeout each, which stalls for tens of seconds when IPv6 is blackholed but IPv4
    answers (or the reverse). The first connection wins and the losers are closed; when all fail, the error comes
    as soon as the last one has."""
    host, port = address
    addrs = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if len(addrs) < 2:
        return socket.create_connection(address, timeout, source_address)
    results: queue.Queue = queue.Queue()
    lock = threading.Lock()
    won = []

    def attempt(family, kind, proto, addr):
        sock = None
        try:
            sock = socket.socket(family, kind, proto)
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(addr)
        except OSError as e:
            if sock:
                sock.close()
            results.put(e)
            return
        with lock:
            first = not won
            if first:
                won.append(sock)
                results.put(sock)
        if not first:
            sock.close()

    deadline = None if timeout in (None, socket._GLOBAL_DEFAULT_TIMEOUT) else time.monotonic() + timeout
    started = failed = 0
    last: OSError | None = None
    while failed < len(addrs):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            with lock:
                if won:
                    won[0].close()
                else:
                    won.append(None)  # a connection finishing later must close itself
            raise TimeoutError(f"connecting to {host}:{port} timed out") from last
        if started < len(addrs):
            family, kind, proto, _, addr = addrs[started]
            threading.Thread(target=attempt, args=(family, kind, proto, addr), daemon=True).start()
            started += 1
        wait = 0.25 if started < len(addrs) else None
        if remaining is not None:
            wait = min(wait, remaining) if wait is not None else remaining
        try:
            got = results.get(timeout=wait)
        except queue.Empty:
            continue
        if isinstance(got, OSError):
            failed, last = failed + 1, got
            continue
        return got
    raise last or OSError(f"no address of {host}:{port} answered")


_orig_init = http.client.HTTPConnection.__init__


def _init(self, *args, **kwargs):
    _orig_init(self, *args, **kwargs)
    self._create_connection = _race_create_connection   # connect() keeps its TCP_NODELAY and its proxy tunnel


http.client.HTTPConnection.__init__ = _init


def field(v) -> str:
    return str(v).replace("\t", " ").replace("\r", "").replace("\n", "\\n")


def say(*parts):
    try:
        print("\t".join(field(p) for p in parts), flush=True)
    except BrokenPipeError:
        os._exit(0)   # the launcher went away


def throttle(cache: Path) -> None:
    """At most PER_MINUTE requests in any minute, counted across runs in cache/requests."""
    log = cache / "requests"
    now = time.time()
    try:
        times = [float(t) for t in log.read_text().split() if now - float(t) < 60]
    except (OSError, ValueError):
        times = []
    if len(times) >= PER_MINUTE:
        time.sleep(60 - (now - times[0]) + 0.1)
    times.append(time.time())
    log.write_text("\n".join(f"{t:.3f}" for t in times[-PER_MINUTE:]))


def get_json(cache: Path, path: str, query: dict | None = None) -> dict:
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
    key = cache / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".json")
    try:
        if time.time() - key.stat().st_mtime < TTL:
            return json.loads(key.read_text(encoding="utf-8"))
    except OSError, ValueError:
        pass  # A missing or damaged entry is a cache miss.
    throttle(cache)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    # Keep the last entry until its replacement is complete, even if the launcher stops this process.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache, delete_on_close=False) as tmp:
        json.dump(data, tmp)
        tmp.close()  # Windows requires the temporary file closed before renaming it.
        Path(tmp.name).replace(key)
    return data


def plain(text: str | None, cap: int = 0) -> str:
    """HTML to plain text (the launcher draws no HTML): a line a paragraph, a list's items after "• "."""
    t = re.sub(r"<li[^>]*>", "\n• ", text or "", flags=re.I)
    t = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</[uo]l>", "\n", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()
    return t[:cap].rstrip() + "…" if cap and len(t) > cap else t


def license_text(raw: str | None) -> str:
    """The license field is HTML (a Creative Commons badge and link, or the author's own words): its name or text."""
    m = re.search(r"creativecommons\.org/licenses/([a-z-]+)/([\d.]+)", raw or "")
    return f"CC {m.group(1).upper()} {m.group(2)}" if m else plain(raw, 300) or "-"


def audio_url(r: dict) -> str:
    """A sound's audio preview (_aPreviewMedia._aMetadata._sAudioUrl), only from GameBanana's preview folder; ""."""
    url = ((r.get("_aPreviewMedia") or {}).get("_aMetadata") or {}).get("_sAudioUrl") or ""
    return url if audio_allowed(url) else ""


def audio_allowed(url: str) -> bool:
    u = urllib.parse.urlparse(url)
    return (u.scheme == "https" and u.hostname == AUDIO_HOST and u.path.startswith(AUDIO_PATH)
            and u.path.lower().endswith(AUDIO_EXT))


def row(r: dict, kind: str = "mod") -> dict:
    img = (r.get("_aPreviewMedia") or {}).get("_aImages") or []
    thumb = f"{img[0]['_sBaseUrl']}/{img[0].get('_sFile220') or img[0]['_sFile']}" if img else ""
    return {"id": r["_idRow"], "name": r.get("_sName", ""), "author": (r.get("_aSubmitter") or {}).get("_sName", ""),
            "likes": r.get("_nLikeCount", 0), "views": r.get("_nViewCount", 0), "date": r.get("_tsDateAdded", 0),
            "category": (r.get("_aRootCategory") or {}).get("_sName", ""), "thumb": thumb,
            "vis": r.get("_sInitialVisibility", "show") or "show", "rated": 1 if r.get("_bHasContentRatings") else 0,
            "audio": audio_url(r),
            "url": r.get("_sProfileUrl", f"https://gamebanana.com/{SECTION[kind]}/{r['_idRow']}")}


def records(data: dict, kind: str) -> list[dict]:
    return [r for r in data.get("_aRecords", []) if r.get("_sModelName", MODEL[kind]) == MODEL[kind]]


def emit(kind: str, r: dict) -> None:
    m = row(r, kind)
    say(kind, m["id"], m["name"], m["author"], m["likes"], m["views"], m["category"], m["url"], m["thumb"],
        m["vis"], m["rated"], *([m["audio"]] if m["audio"] else []))


def listing(data: dict, page: int, kind: str) -> int:
    for r in records(data, kind):
        emit(kind, r)
    say("page", page, (data.get("_aMetadata") or {}).get("_nRecordCount", 0))
    return 0


def section(fetch, kind: str, totals: dict[str, int]):
    """A section's records in GameBanana's order, POOL_FETCH at a time, each page asked only when the merge reaches
    it (fetch(kind, n): its n-th page); its total into totals."""
    n = 1
    while True:
        data = fetch(kind, n)
        totals[kind] = (data.get("_aMetadata") or {}).get("_nRecordCount", 0)
        yield from ((kind, r) for r in records(data, kind))
        if len(data.get("_aRecords", [])) < POOL_FETCH or n * POOL_FETCH >= totals[kind]:
            return
        n += 1


def pool(fetch, page: int, sort: str) -> int:
    """Page `page` of mods and sounds as one list: both sections merged by sort's field (heapq.merge only
    interleaves: each keeps GameBanana's own order), paged as one. Page n asks each section for its first n * 20 at
    most, cached as any answer."""
    totals: dict[str, int] = {}
    merged = heapq.merge(*(section(fetch, k, totals) for k in sorted(MODEL)),
                         key=lambda kr: kr[1].get(MERGE_BY[sort]) or 0, reverse=True)
    for kind, r in itertools.islice(merged, (page - 1) * PER_PAGE, page * PER_PAGE):
        emit(kind, r)
    say("page", page, sum(totals.values()))
    return 0


def info(cache: Path, mod_id: int, kind: str = "mod") -> dict:
    p = get_json(cache, f"{MODEL[kind]}/{mod_id}/ProfilePage")
    if (p.get("_aGame") or {}).get("_idRow") != GAME:
        raise LookupError(f"{kind} {mod_id} is not a Mario Kart World {kind}")
    files = [{"id": f["_idRow"], "name": f.get("_sFile", ""), "size": f.get("_nFilesize", 0),
              "md5": f.get("_sMd5Checksum", ""), "scan": f.get("_sAvResult", ""),
              "note": plain(f.get("_sDescription"), 200), "url": f.get("_sDownloadUrl", "")}
             for f in p.get("_aFiles") or []]
    shots = [(f"{i['_sBaseUrl']}/{i.get('_sFile530') or i['_sFile']}", f"{i['_sBaseUrl']}/{i['_sFile']}")
             for i in ((p.get("_aPreviewMedia") or {}).get("_aImages") or [])[:6]]
    ratings = ", ".join((p.get("_aContentRatings") or {}).values())
    category = (p.get("_aCategory") or p.get("_aRootCategory") or {}).get("_sName", "")
    return {"id": mod_id, "name": p.get("_sName", ""), "images": shots, "author": (p.get("_aSubmitter") or {}).get("_sName", ""),
            "text": plain(p.get("_sText"), 1500), "text_long": plain(p.get("_sText"), 4000), "license": license_text(p.get("_sLicense")),
            "url": p.get("_sProfileUrl", f"https://gamebanana.com/{SECTION[kind]}/{mod_id}"), "version": p.get("_sVersion", ""),
            "vis": p.get("_sInitialVisibility", "show") or "show", "ratings": ratings, "files": files,
            "category": category, "audio": audio_url(p), "likes": p.get("_nLikeCount"), "downloads": p.get("_nDownloadCount"),
            "views": p.get("_nViewCount"), "date_added": p.get("_tsDateAdded"), "date_updated": p.get("_tsDateUpdated")}


def keep_meta(cache: Path, m: dict, f: dict, out: Path) -> None:
    """What GameBanana says of the mod, beside the file downloaded (<file>.gamebanana.json) with its first picture
    (<file>.gamebanana.<ext>): import.py copies them into the mod's folder (.gamebanana/), and the Mods page shows
    them. Missing parts are left out; a picture that does not come is no picture."""
    meta = {"source": "gamebanana", "id": m["id"], "name": m["name"], "author": m["author"], "version": m["version"],
            "category": m.get("category", ""), "license": m["license"], "url": m["url"], "text": m.get("text_long", m["text"]),
            "file_id": f["id"], "file_name": f["name"], "file_size": f["size"], "downloaded": int(time.time())}
    for key in ("likes", "downloads", "views", "date_added", "date_updated"):
        if isinstance(m.get(key), int):
            meta[key] = m[key]
    side = out.with_name(out.name + ".gamebanana.json")
    for old in out.parent.glob(glob_escape(out.name) + ".gamebanana.*"):
        old.unlink(missing_ok=True)   # an earlier download's picture
    if m["images"] and (pic := fetch_image(cache, m["images"][0][0])):
        thumb = out.with_name(out.name + ".gamebanana" + pic.suffix.lower())
        thumb.write_bytes(pic.read_bytes())
        meta["thumb"] = thumb.name
    side.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def glob_escape(name: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", name)


def download(cache: Path, mod_id: int, file_id: int, dest: Path, kind: str = "mod") -> int:
    m = info(cache, mod_id, kind)
    f = next((f for f in m["files"] if f["id"] == file_id), None)
    if not f:
        say("error", "notfound", f"file {file_id} is not one of {kind} {mod_id}'s")
        return 1
    if f["scan"] != "clean":
        say("error", "unsafe", f"GameBanana's scan says {f['scan'] or 'nothing'}")
        return 1
    url = f["url"] or f"https://gamebanana.com/dl/{file_id}"
    if urllib.parse.urlparse(url).hostname != "gamebanana.com":
        say("error", "unsafe", url)
        return 1
    name = re.sub(r"[^\w.\- ]", "_", f["name"]) or f"{file_id}.zip"
    dest.mkdir(parents=True, exist_ok=True)
    out, part = dest / name, dest / (name + ".part")
    throttle(cache)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    md5, done, last = hashlib.md5(), 0, 0.0
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as o:
        host = urllib.parse.urlparse(r.geturl()).hostname or ""
        if host != "gamebanana.com" and not host.endswith(".gamebanana.com"):   # files.gamebanana.com after the 302
            say("error", "unsafe", r.geturl())
            return 1
        while chunk := r.read(1 << 16):
            o.write(chunk)
            md5.update(chunk)
            done += len(chunk)
            if time.time() - last > 0.2:
                say("progress", done, f["size"])
                last = time.time()
    if f["md5"] and md5.hexdigest() != f["md5"].lower():
        part.unlink(missing_ok=True)
        say("error", "md5", f"{md5.hexdigest()} against {f['md5']}")
        return 1
    part.replace(out)
    try:
        keep_meta(cache, m, f, out)
    except OSError:
        pass   # the mod still installs, without its details
    say("progress", done, f["size"])
    say("done", out)
    return 0


def fetch_image(cache: Path, url: str) -> Path | None:
    """A picture into cache/img once (named by its URL's hash), only from GameBanana's image host; None when it does
    not come."""
    if urllib.parse.urlparse(url).hostname != "images.gamebanana.com":
        return None
    out = cache / "img"
    out.mkdir(exist_ok=True)
    path = out / (hashlib.sha256(url.encode()).hexdigest()[:24] + os.path.splitext(urllib.parse.urlparse(url).path)[1])
    if not path.is_file():
        throttle(cache)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read(4 << 20)   # a preview is tens of KB; 4 MB at most
            with tempfile.NamedTemporaryFile(dir=out, delete_on_close=False) as tmp:
                tmp.close()
                Path(tmp.name).write_bytes(data)
                Path(tmp.name).replace(path)
        except OSError:
            return None
    return path


def images(cache: Path, urls: list[str]) -> int:
    """Each picture into cache/img; a picture that does not come is just not shown."""
    for url in urls:
        if path := fetch_image(cache, url):
            say("image", url, path)
    return 0


def fetch_audio(cache: Path, url: str) -> Path | None:
    """A sound's audio preview into cache/audio once (named by its URL's hash), only from GameBanana's preview folder
    and at most AUDIO_MAX bytes; None when it does not come (the card just stays silent)."""
    if not audio_allowed(url):
        return None
    out = cache / "audio"
    out.mkdir(exist_ok=True)
    path = out / (hashlib.sha256(url.encode()).hexdigest()[:24] + os.path.splitext(urllib.parse.urlparse(url).path)[1].lower())
    if not path.is_file():
        throttle(cache)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as r:
                if urllib.parse.urlparse(r.geturl()).hostname != AUDIO_HOST:
                    return None
                data = r.read(AUDIO_MAX + 1)
            if len(data) > AUDIO_MAX:
                return None
            with tempfile.NamedTemporaryFile(dir=out, delete_on_close=False) as tmp:
                tmp.close()
                Path(tmp.name).write_bytes(data)
                Path(tmp.name).replace(path)
        except OSError:
            return None
    return path


def audio(cache: Path, url: str) -> int:
    if path := fetch_audio(cache, url):
        say("audio", url, path)
        return 0
    say("error", "unsafe" if not audio_allowed(url) else "net", url)
    return 1


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # mods_browse.cpp reads this pipe as UTF-8
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--kind", choices=[*sorted(MODEL), "all"], default="mod")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("browse")
    b.add_argument("--page", type=int, default=1)
    b.add_argument("--sort", choices=sorted(SORTS), default="downloads")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--page", type=int, default=1)
    i = sub.add_parser("info")
    i.add_argument("mod_id", type=int)
    d = sub.add_parser("download")
    d.add_argument("mod_id", type=int)
    d.add_argument("file_id", type=int)
    d.add_argument("dest", type=Path)
    im = sub.add_parser("images")
    im.add_argument("urls", nargs="+")
    au = sub.add_parser("audio")
    au.add_argument("url")
    args = ap.parse_args()
    if args.kind == "all" and args.cmd in ("info", "download"):
        ap.error("--kind all is for browse and search: a page or a download is a mod's or a sound's")
    args.cache.mkdir(parents=True, exist_ok=True)
    try:
        if args.cmd == "browse":
            q = {"_aFilters[Generic_Game]": GAME, "_sSort": SORTS[args.sort]}
            if args.kind == "all":
                fetch = lambda k, n: get_json(args.cache, f"{MODEL[k]}/Index", {**q, "_nPage": n, "_nPerpage": POOL_FETCH})  # noqa: E731
                return pool(fetch, args.page, args.sort)
            q |= {"_nPage": args.page, "_nPerpage": PER_PAGE}
            return listing(get_json(args.cache, f"{MODEL[args.kind]}/Index", q), args.page, args.kind)
        if args.cmd == "search":
            q = {"_sSearchString": args.query, "_idGameRow": GAME}
            if args.kind == "all":
                fetch = lambda k, n: get_json(args.cache, "Util/Search/Results",  # noqa: E731
                                              {**q, "_sModelName": MODEL[k], "_nPage": n, "_nPerpage": POOL_FETCH})
                return pool(fetch, args.page, "downloads")
            q |= {"_sModelName": MODEL[args.kind], "_nPage": args.page, "_nPerpage": PER_PAGE}
            return listing(get_json(args.cache, "Util/Search/Results", q), args.page, args.kind)
        if args.cmd == "info":
            m = info(args.cache, args.mod_id, args.kind)
            say("info", m["id"], m["name"], m["author"], m["license"], m["url"], m["version"], m["vis"], m["ratings"])
            say("text", m["text"])
            for f in m["files"]:
                say("file", f["id"], f["name"], f["size"], f["scan"], f["note"])
            for small, full in m["images"]:
                say("image", small, full)
            if m.get("audio"):
                say("audio", m["audio"])
            return 0
        if args.cmd == "images":
            return images(args.cache, args.urls)
        if args.cmd == "audio":
            return audio(args.cache, args.url)
        return download(args.cache, args.mod_id, args.file_id, args.dest, args.kind)
    except LookupError as e:
        say("error", "notfound", e)
    except (OSError, ValueError) as e:   # urllib's errors are OSErrors; a bad answer, ValueError
        say("error", "net", e)
    return 1


if __name__ == "__main__":
    sys.exit(main())
