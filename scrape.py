#!/usr/bin/env python3
"""Snapshot scraper for Pulse.

Reads the source list embedded in index.html (<script id="sources">), fetches every
feed, and writes feed.json next to it. Stdlib only, so it runs on a bare GitHub
Actions runner. The web page loads feed.json instantly and then scrapes live on top.
"""
import gzip
import html
import zlib
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
PER_SOURCE = 15
UA = "Mozilla/5.0 (compatible; PulseFeed/1.0; +https://github.com)"


def load_sources():
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<script type="application/json" id="sources">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))


def get(url, ua=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    elif r.headers.get("Content-Encoding") == "deflate":
        raw = zlib.decompress(raw)
    if not raw.strip():
        raise ValueError("empty body")
    return raw


def local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def strip_html(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def first_img(s):
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', s or "", re.I)
    return html.unescape(m.group(1)) if m else ""


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_feed(raw, src):
    root = ET.fromstring(raw)
    nodes = [e for e in root.iter() if local(e.tag) in ("item", "entry")]
    out = []
    for n in nodes[:PER_SOURCE]:
        f = {"title": "", "link": "", "date": "", "img": "", "desc": "", "content": ""}
        for c in n:
            t = local(c.tag)
            txt = (c.text or "").strip()
            if t == "title":
                f["title"] = txt
            elif t == "link":
                href = c.get("href")
                if href and c.get("rel", "alternate") == "alternate":
                    f["link"] = f["link"] or href
                elif txt:
                    f["link"] = f["link"] or txt
            elif t in ("pubdate", "published", "updated", "date") and not f["date"]:
                f["date"] = txt
            elif t in ("description", "summary"):
                f["desc"] = f["desc"] or txt
            elif t in ("content", "thumbnail") and c.get("url"):
                if f["img"]:
                    continue
                if t == "thumbnail" or (c.get("medium") == "image" or "image" in (c.get("type") or "") or re.search(r"\.(jpe?g|png|webp|gif)", c.get("url"), re.I)):
                    f["img"] = c.get("url")
            elif t in ("encoded", "content"):
                f["content"] = f["content"] or txt
            elif t == "enclosure" and "image" in (c.get("type") or "") and not f["img"]:
                f["img"] = c.get("url") or ""
            elif t == "group":
                for g in c:
                    if local(g.tag) in ("content", "thumbnail") and g.get("url") and not f["img"]:
                        f["img"] = g.get("url")
            elif t == "image" and not f["img"]:
                f["img"] = c.get("href") or c.get("url") or txt
        if not f["link"] or not f["title"]:
            continue
        img = f["img"] or first_img(f["content"]) or first_img(f["desc"])
        out.append({
            "src": src["id"],
            "title": strip_html(f["title"]),
            "link": f["link"],
            "date": parse_date(f["date"]) or "",
            "img": img if img.startswith("http") else "",
            "text": strip_html(f["desc"] or f["content"])[:3000],
        })
    return out


def parse_hf(raw, src):
    out = []
    for p in json.loads(raw)[:PER_SOURCE]:
        paper = p.get("paper", {})
        out.append({
            "src": src["id"],
            "title": p.get("title") or paper.get("title", ""),
            "link": "https://huggingface.co/papers/" + paper.get("id", ""),
            "date": p.get("publishedAt", ""),
            "img": p.get("thumbnail", ""),
            "text": (p.get("summary") or paper.get("summary", ""))[:500],
            "score": int(paper.get("upvotes") or 0),
            "scoreLabel": "upvotes",
        })
    return out


R2J_LOCK = threading.Lock()


def via_rss2json(src):
    """Fallback for hosts that block datacenter IPs (e.g. *.substack.com from GitHub runners).
    Calls are serialised and spaced out, because rss2json rate-limits bursts."""
    url = "https://api.rss2json.com/v1/api.json?rss_url=" + urllib.parse.quote(src["url"], safe="")
    with R2J_LOCK:
        for wait in (0, 4, 10):
            time.sleep(wait or 1.5)
            try:
                d = json.loads(get(url))
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or wait == 10:
                    raise
    if d.get("status") != "ok" or not d.get("items"):
        raise ValueError(d.get("message") or "rss2json empty")
    out = []
    for it in d["items"][:PER_SOURCE]:
        enc = it.get("enclosure") if isinstance(it.get("enclosure"), dict) else {}
        img = it.get("thumbnail") or (enc.get("link") if "image" in (enc.get("type") or "") else "") \
            or first_img(it.get("content")) or first_img(it.get("description"))
        out.append({
            "src": src["id"],
            "title": strip_html(it.get("title", "")),
            "link": it.get("link", ""),
            "date": parse_date((it.get("pubDate") or "").replace(" ", "T") + "Z") if it.get("pubDate") else "",
            "img": img if (img or "").startswith("http") else "",
            "text": strip_html(it.get("description") or it.get("content") or "")[:500],
        })
    return [o for o in out if o["link"] and o["title"]]


def scrape(src):
    errs = []
    for attempt in ("direct", "plain-ua", "rss2json"):
        try:
            if attempt == "rss2json":
                if src.get("type") == "hf":
                    break
                items = via_rss2json(src)
            else:
                raw = get(src["url"], ua=None if attempt == "direct" else "Mozilla/5.0")
                items = parse_hf(raw, src) if src.get("type") == "hf" else parse_feed(raw, src)
            if items:
                return src["id"], items, None, attempt
            raise ValueError("no items")
        except Exception as e:  # one bad feed must not sink the snapshot
            errs.append(f"{attempt}: {type(e).__name__}: {e}"[:120])
    return src["id"], [], " | ".join(errs), None


# ---------------------------------------------------------------- image + score enrichment
JUNK_IMG = re.compile(r"pixel|tracking|1x1|spacer|blank\.gif|gravatar\.com/avatar|/avatars?/|favicon|logo|tldr-share|-social\.(jpe?g|png)|default[-_]?(og|share|image)", re.I)
TINY = re.compile(r"[_/-](\d{2,4})x(\d{2,4})[._/-]")


def clean_img(u):
    if not u or not u.startswith("http") or JUNK_IMG.search(u):
        return ""
    m = TINY.search(u)
    if m and int(m.group(1)) < 400 and int(m.group(2)) < 400:
        return ""
    # upgrade known small thumbnails to phone-width images
    u = re.sub(r"(ichef\.bbci\.co\.uk/(?:ace|news)/(?:standard|ws))/\d{2,4}/", r"\1/976/", u)
    u = re.sub(r"(thgim\.com/.*?/alternates/)[A-Z]+_\d+(/)", r"\1LANDSCAPE_1200\2", u)
    return u


OG_RE = [re.compile(p, re.I) for p in (
    r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::secure_url)?|twitter:image(?::src)?)["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\'](?:og:image|twitter:image)',
)]


def og_image(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; PulseFeed/1.0)", "Accept": "text/html"})
        with urllib.request.urlopen(req, timeout=10) as r:
            page = r.read(400_000)
        if page[:2] == b"\x1f\x8b":
            page = gzip.decompress(page)
        page = page.decode("utf-8", "ignore")
        for rx in OG_RE:
            m = rx.search(page)
            if m:
                return urllib.parse.urljoin(url, html.unescape(m.group(1)))
    except Exception:
        pass
    return ""


def drop_brand_images(items):
    """An image reused on 3+ posts of one source is a logo / share card, not a photo."""
    seen = {}
    for i in items:
        if i["img"]:
            seen[(i["src"], i["img"])] = seen.get((i["src"], i["img"]), 0) + 1
    for i in items:
        if i["img"] and seen[(i["src"], i["img"])] >= 3:
            i["img"] = ""


def enrich(items, prev_items):
    # Hacker News: lift points/comments out of the boilerplate description
    for i in items:
        m = re.search(r"Points:\s*(\d+)", i.get("text", ""))
        if m:
            i["score"], i["scoreLabel"] = int(m.group(1)), "points"
            c = re.search(r"# Comments:\s*(\d+)", i["text"])
            if c:
                i["comments"] = int(c.group(1))
            i["text"] = re.sub(r"Article URL:.*?(Points:\s*\d+)?\s*(# Comments:\s*\d+)?\s*$", "", i["text"]).strip()
        i["img"] = clean_img(i.get("img", ""))
    drop_brand_images(items)
    # Fill missing images from each article's own preview image (og:image). Reuse last run's finds.
    cache = {p["link"]: p["img"] for p in prev_items if p.get("img") and p.get("ogimg")}
    now = datetime.now(timezone.utc)

    def fresh(i):
        try:
            return (now - datetime.fromisoformat(i["date"].replace("Z", "+00:00"))).days < 10
        except Exception:
            return True

    todo = [i for i in items if not i["img"] and fresh(i)]
    for i in todo:
        if i["link"] in cache:
            i["img"], i["ogimg"] = cache[i["link"]], True
    todo = [i for i in todo if not i["img"]]
    with ThreadPoolExecutor(16) as pool:
        for i, img in zip(todo, pool.map(lambda x: og_image(x["link"]), todo)):
            img = clean_img(img)
            if img:
                i["img"], i["ogimg"] = img, True
    drop_brand_images(items)
    for i in items:
        i["text"] = i.get("text", "")[:500]
    have = sum(1 for i in items if i["img"])
    print(f"images: {have}/{len(items)} ({have * 100 // max(1, len(items))}%), og:image looked up for {len(todo)}")


def main():
    sources = load_sources()
    # Last good snapshot: a source that fails this run keeps its previous stories.
    try:
        prev = json.loads((ROOT / "feed.json").read_text(encoding="utf-8"))
    except Exception:
        prev = {"items": [], "status": {}}
    items, status = [], {}
    with ThreadPoolExecutor(12) as pool:
        for sid, got, err, via in pool.map(scrape, sources):
            stale = False
            if not got:
                got = [i for i in prev.get("items", []) if i.get("src") == sid]
                stale = bool(got)
            items += got
            status[sid] = {"count": len(got), "error": err, "via": via or ("previous snapshot" if stale else None)}
            tag = "OK " if via else ("OLD" if stale else "ERR")
            print(f"{tag} {len(got):>3}  {sid:<14} {via or ''}  {err or ''}")
    enrich(items, prev.get("items", []))
    out = {"generated": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "status": status, "items": items}
    (ROOT / "feed.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    fresh = sum(1 for s in status.values() if s["via"] and s["via"] != "previous snapshot")
    print(f"\n{len(items)} items, {fresh}/{len(sources)} sources fresh -> feed.json")
    if fresh == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
