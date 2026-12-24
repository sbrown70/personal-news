#!/usr/bin/env python3
"""Build the personal news page.

Fetches every public feed in sources.yaml, drops filtered stories, merges
duplicate coverage of the same story into one card, and writes a static site
to ./site. No logins or API keys are used anywhere.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import math
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import feedparser
import numpy as np
import requests
import yaml

ROOT = Path(__file__).resolve().parent
USER_AGENT = "Mozilla/5.0 (compatible; personal-news-aggregator/1.0)"
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def log(*args):
    print(*args, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- text utils

class _Stripper(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    # Tags that sit inside a word or sentence ("<b>U.S.</b>'s"): no space around them. Any other tag is a break.
    INLINE = {"a", "abbr", "b", "bdi", "cite", "code", "em", "font", "i", "mark", "q", "s", "small", "span",
              "strong", "sub", "sup", "u"}

    def _gap(self, tag):
        if tag not in self.INLINE:
            self.parts.append(" ")

    def handle_starttag(self, tag, attrs):
        self._gap(tag)

    def handle_endtag(self, tag):
        self._gap(tag)

    def handle_data(self, data):
        self.parts.append(data)


def strip_html(text: str) -> str:
    if not text:
        return ""
    s = _Stripper()
    try:
        s.feed(text)
        out = "".join(s.parts)
    except Exception:
        out = re.sub(r"<[^>]+>", " ", text)
    out = html.unescape(out)
    return re.sub(r"\s+", " ", out).strip()


def truncate(text: str, n: int = 300) -> str:
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "…"


TRACKING_PARAMS = re.compile(r"^(utm_.*|mc_.*|(smid|smtyp|ref|ref_src|cmpid|partner|emc|itid|fbclid|gclid)$)", re.I)


def normalize_url(url: str) -> str:
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = p.netloc.lower().removeprefix("www.")
    query = [(k, v) for k, v in parse_qsl(p.query) if not TRACKING_PARAMS.match(k)]
    if host.endswith("nytimes.com") or host.endswith("washingtonpost.com"):
        query = []
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def item_id(norm_url: str) -> str:
    return hashlib.sha1(norm_url.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- fetching

def http_get(url: str, timeout: int = 25) -> requests.Response:
    return requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}, timeout=timeout)


def parse_feed(url: str, timeout: int = 25):
    resp = http_get(url, timeout=timeout)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    if not feed.entries:
        raise ValueError("no entries" + (f" ({feed.bozo_exception})" if feed.bozo else ""))
    return feed


def discover_feeds(site: str) -> list[str]:
    resp = http_get(site)
    resp.raise_for_status()
    links = re.findall(r"<link[^>]+>", resp.text, re.I)
    found = []
    for tag in links:
        if re.search(r"application/(rss|atom)\+xml", tag, re.I):
            m = re.search(r'href=["\']([^"\']+)', tag, re.I)
            if m:
                found.append(urljoin(site, html.unescape(m.group(1))))
    return found


def entry_time(e) -> float | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = e.get(key)
        if t:
            return float(calendar.timegm(t))
    return None


def fetch_source(src: dict) -> dict:
    """Return {'status':..., 'url':..., 'entries':[...]} for one source, plus how long it took."""
    t0 = time.monotonic()
    res = _fetch_source(src)
    res["secs"] = time.monotonic() - t0
    return res


def _fetch_source(src: dict) -> dict:
    errors = []
    candidates = list(src.get("urls", []))
    wait = src.get("timeout", 25)
    feed = used = None
    for url in candidates:
        try:
            feed, used = parse_feed(url, wait), url
            break
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{url}: {ex}")
    if feed is None and src.get("site"):
        try:
            for url in discover_feeds(src["site"]):
                if url in candidates:
                    continue
                try:
                    feed, used = parse_feed(url), url
                    break
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{url}: {ex}")
            else:
                errors.append(f"{src['site']}: no feed found on homepage")
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{src['site']}: {ex}")
    if feed is None:
        return {"ok": False, "url": None, "entries": [], "errors": errors}

    entries = []
    for rank, e in enumerate(feed.entries):
        link = e.get("link") or ""
        title = strip_html(e.get("title", ""))
        if not title or not re.match(r"https?://", link, re.I):
            continue
        summary = strip_html(e.get("summary", "") or e.get("description", ""))
        if src.get("google_news"):
            # "Headline - ESPN" -> "Headline"; the summary just repeats the headline.
            title = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", title)
        if summary.startswith(title[:60]):
            summary = ""
        if len(title.split()) < src.get("min_title_words", 4):
            continue  # section index pages and teasers ("Chevrolet News", "Here's the latest.")
        tags = [t.get("term", "") for t in e.get("tags", []) if t.get("term")]
        entries.append({
            "url": link,
            "title": title,
            "summary": truncate(summary, 400),
            "published": entry_time(e),
            "tags": tags,
            "author": e.get("author", "") or "",
            "via": strip_html((e.get("source") or {}).get("title", "")),  # Google News: the outlet behind the link
            "rank": rank,  # position in the feed; on NYT's home-page feed this is editors' placement
        })
    return {"ok": True, "url": used, "entries": entries, "errors": errors,
            "backup": bool(candidates) and used != candidates[0]}


# ---------------------------------------------------------------- filtering

def make_filter(rules: dict):
    url_bits = [s.lower() for s in rules.get("url_contains", [])]
    cats = {s.lower() for s in rules.get("categories", [])}
    words = rules.get("title_words", [])
    title_re = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.I) if words else None

    def reason(entry: dict) -> str | None:
        u = entry["url"].lower()
        for b in url_bits:
            if b in u:
                return f"url contains {b}"
        for t in entry.get("tags", []):
            if t.lower().strip() in cats:
                return f"category {t}"
        if title_re:
            m = title_re.search(entry["title"])
            if m:
                return f"headline word '{m.group(1)}'"
        return None

    return reason


# ---------------------------------------------------------------- selection

def _rx(patterns) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in patterns or []]


class Selector:
    """Decides which stories reach the main page.

    Two steps:
      1. held_reason(): per-story drops for rumor and clickbait headlines on the
         sources that opt in (rumor_rules, drop_titles, drop_question_headlines).
      2. pass_signal(): for sources marked `gate: true`, a single-outlet story is
         shown only if it carries an importance signal: an allow-listed byline,
         NYT front-page placement, an editors'-pick URL (WaPo's The 7), scoop or
         feature language, or a source-specific keyword. Stories covered by two or
         more outlets always pass (that check happens per card, in build()).
    Anything that fails goes to the "Held back" tab instead of disappearing.
    """

    def __init__(self, cfg: dict, sources: list[dict]):
        sel = cfg.get("selection", {})
        self.rumor = _rx(sel.get("rumor_patterns"))
        self.scoop = _rx(sel.get("scoop_patterns"))
        self.feature = _rx(sel.get("feature_patterns"))
        self.picks = {k.lower(): v for k, v in (sel.get("editor_pick_urls") or {}).items()}
        for src in sources:
            src["_drop"] = _rx(src.get("drop_titles"))
            src["_keep"] = _rx(src.get("keep_titles"))
            src["_keywords"] = _rx(src.get("pass_keywords"))
            src["_authors"] = [a.lower() for a in src.get("pass_authors", [])]

    @staticmethod
    def author_ok(it: dict, src: dict) -> bool:
        a = (it.get("author") or "").lower()
        return bool(a) and any(name in a for name in src["_authors"])

    def held_reason(self, it: dict, src: dict) -> str | None:
        if self.author_ok(it, src):
            return None
        title = it["title"]
        if src.get("rumor_rules"):
            for p in self.rumor:
                if p.search(title):
                    return "rumor/speculation"
        rescued = any(p.search(title) for p in src["_keep"])
        for p in ([] if rescued else src["_drop"]):
            if p.search(title):
                return "clickbait/marketing"
        if src.get("drop_question_headlines") and title.rstrip().endswith("?"):
            return "question headline"
        return None

    def pass_signal(self, it: dict, src: dict) -> str | None:
        """Return why this story may show on its own, or None."""
        if not src.get("gate"):
            return "source"
        if self.author_ok(it, src):
            return "byline"
        if it.get("front_page"):
            return "NYT front page"
        url = it["url"].lower()
        for frag, label in self.picks.items():
            if frag in url:
                return label
        text = f"{it['title']} {it.get('summary', '')}"
        if any(p.search(text) for p in self.scoop):
            return "Scoop"
        if any(p.search(text) for p in self.feature):
            return "Feature"
        if any(p.search(it["title"]) for p in src["_keywords"]):
            return "keyword"
        return None


def standalone(it: dict, src: dict) -> bool:
    """True if this story should keep its own card (analysis rules in sources.yaml)."""
    if src.get("standalone"):
        return True
    author = (it.get("author") or "").lower()
    if any(a.lower() in author for a in src.get("standalone_authors", [])):
        return True
    title = it["title"]
    if any(re.search(p, title, re.I) for p in src.get("standalone_titles", [])):
        return True
    if src.get("merge_only_news"):
        if any(re.search(p, title, re.I) for p in src.get("analysis_patterns", [])):
            return True
        return not any(re.search(p, title, re.I) for p in src.get("news_patterns", []))
    return False


# Signals worth showing as a small label on the card.
VISIBLE_SIGNALS = ("NYT front page", "WaPo The 7", "Scoop", "Feature", "Claude pick", "Your pick")


# ---------------------------------------------------------------- similarity

def embed(texts: list[str]) -> np.ndarray:
    """Sentence embeddings (normalized). Falls back to TF-IDF if the model can't load."""
    try:
        if os.environ.get("NEWS_TFIDF_ONLY"):
            raise RuntimeError("NEWS_TFIDF_ONLY is set")
        from fastembed import TextEmbedding

        cache = os.environ.get("FASTEMBED_CACHE_PATH", str(ROOT / ".cache" / "fastembed"))
        t0 = time.monotonic()
        model = TextEmbedding(EMBED_MODEL, cache_dir=cache)
        t1 = time.monotonic()
        vecs = np.array(list(model.embed(texts, batch_size=64)), dtype=np.float32)
        log(f"   embedding: model load {t1 - t0:.1f}s, {len(texts)} texts {time.monotonic() - t1:.1f}s")
        method = "embeddings"
    except Exception as ex:  # noqa: BLE001
        log(f"!! embedding model unavailable ({ex}); falling back to TF-IDF")
        vecs = tfidf(texts)
        method = "tfidf"
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1
    embed.method = method
    return vecs / norms


STOP = set("""a an the and or but of to in on for with at by from as is are was were be been it its this that
these those he she they we you i his her their our your not no yes will would can could has have had do does did
about after before over under into out up down new more most than then so if what who how why when where which
says said say just also amid""".split())


def tfidf(texts: list[str]) -> np.ndarray:
    docs = [[w for w in re.findall(r"[a-z0-9']+", t.lower()) if w not in STOP and len(w) > 2] for t in texts]
    vocab: dict[str, int] = {}
    df = Counter()
    for d in docs:
        df.update(set(d))
    for w, c in df.items():
        if c >= 2:
            vocab[w] = len(vocab)
    n = len(docs)
    mat = np.zeros((n, max(len(vocab), 1)), dtype=np.float32)
    for i, d in enumerate(docs):
        for w, c in Counter(d).items():
            j = vocab.get(w)
            if j is not None:
                mat[i, j] = (1 + math.log(c)) * math.log((1 + n) / (1 + df[w]))
    return mat


def cluster(items: list[dict], threshold: float, window_h: float, lex_weight: float = 0.3,
            forced: dict | None = None, quiet: bool = False) -> tuple[list[list[int]], list[tuple[int, int, float]]]:
    """Average-linkage clustering, restricted to a time window.

    `forced` maps (id_a, id_b) (sorted) to "same" or "different": verdicts from
    the Claude review that override the similarity score for that pair.
    Returns (groups, borderline): borderline lists cross-outlet pairs scoring
    within 0.1 of the threshold that have no verdict yet, for the next review.

    Similarity = sentence-embedding cosine + lex_weight * TF-IDF cosine. The
    embedding catches paraphrases ("Fed holds rates" / "Federal Reserve leaves
    rates unchanged"); the TF-IDF term rewards shared rare words (names, places),
    which keeps same-topic-but-different stories (two prospect lists) apart.
    """
    n = len(items)
    if n == 0:
        return [], []
    if n == 1:
        return [[0]], []
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform

    texts = [f"{it['title']}. {it['summary'][:300]}" for it in items]
    vecs = embed(texts)
    emb = vecs @ vecs.T
    lex_vecs = tfidf(texts)
    lex_vecs /= np.maximum(np.linalg.norm(lex_vecs, axis=1, keepdims=True), 1e-9)
    sim = emb + lex_weight * (lex_vecs @ lex_vecs.T)
    times = np.array([it["time"] for it in items], dtype=np.float64)
    far = np.abs(times[:, None] - times[None, :]) > window_h * 3600
    sim[far] = 0.0
    # Two stories from the same outlet only merge if they are very close
    # (e.g. the same article listed under two section feeds with different URLs).
    outlets = np.array([it["outlet"] for it in items])
    same = outlets[:, None] == outlets[None, :]
    sim[same & (emb < 0.9)] = 0.0
    top = 1.0 + lex_weight
    decided = np.zeros_like(sim, dtype=bool)
    if forced:
        index = {it["id"]: k for k, it in enumerate(items)}
        for (a, b), verdict in forced.items():
            if a in index and b in index:
                i, j = index[a], index[b]
                sim[i, j] = sim[j, i] = top if verdict == "same" else 0.0
                decided[i, j] = decided[j, i] = True
    # Analysis pieces (see standalone rules in sources.yaml) never merge, whatever the score
    # or review verdict, and aren't sent to the review as pairs.
    alone = np.array([bool(it.get("_alone")) for it in items])
    if alone.any():
        sim[alone, :] = 0.0
        sim[:, alone] = 0.0
        decided[alone, :] = True
        decided[:, alone] = True
    # Companion stories (Axios, Semafor) don't take part in merging, so they can't glue two
    # stories together; afterwards each joins the one card it matches best (see below).
    comp = np.array([bool(it.get("_comp")) for it in items])
    sim_att = sim.copy()
    if comp.any():
        sim[comp, :] = 0.0
        sim[:, comp] = 0.0
        decided[comp, :] = True
        decided[:, comp] = True
    iu = np.triu_indices(n, 1)
    band = ((np.abs(sim[iu] - threshold) < 0.1) & (outlets[iu[0]] != outlets[iu[1]]) & ~decided[iu])
    borderline = [(int(i), int(j), float(v)) for i, j, v in zip(iu[0][band], iu[1][band], sim[iu][band])]
    np.fill_diagonal(sim, top)
    dist = np.clip(top - sim, 0.0, 3.0)
    dist = (dist + dist.T) / 2
    np.fill_diagonal(dist, 0.0)

    if os.environ.get("NEWS_DEBUG") and not quiet:
        _debug_pairs(items, sim, outlets, threshold)
    if os.environ.get("NEWS_DUMP") and not quiet:
        _dump(items, vecs)

    z = linkage(squareform(dist, checks=False), method="average")
    labels = fcluster(z, t=top - threshold, criterion="distance")
    groups: dict[int, list[int]] = {}
    for i, lab in enumerate(labels):
        groups.setdefault(int(lab), []).append(i)
    out = [g for g in groups.values() if not comp[g[0]]]
    if comp.any():
        # Each companion story joins the card it matches best on average (at least the merge
        # threshold), and a card takes at most one link per companion outlet.
        best: dict[tuple[int, str], tuple[float, int]] = {}
        for c in np.where(comp)[0]:
            if not out:
                break
            score, k = max((float(sim_att[c, g].mean()), k) for k, g in enumerate(out))
            key = (k, str(outlets[c]))
            if score >= threshold and score > best.get(key, (0.0, -1))[0]:
                best[key] = (score, int(c))
        taken = set()
        for (k, _), (_, c) in best.items():
            out[k].append(c)
            taken.add(c)
        out += [[int(c)] for c in np.where(comp)[0] if c not in taken]  # skipped later
    return out, borderline


def _dump(items, vecs):
    """Print stories and their vectors as one compressed line, for tuning offline."""
    import base64
    import gzip

    blob = {
        "items": [{k: it[k] for k in ("title", "summary", "outlet", "section", "time")} for it in items],
        "vecs": base64.b64encode(vecs.astype(np.float16).tobytes()).decode(),
        "dim": int(vecs.shape[1]),
        "variants": {},
    }
    # Optional: extra models to compare, e.g. NEWS_DUMP_MODELS="BAAI/bge-small-en-v1.5,BAAI/bge-base-en-v1.5"
    from fastembed import TextEmbedding

    cache = os.environ.get("FASTEMBED_CACHE_PATH", str(ROOT / ".cache" / "fastembed"))
    for name in filter(None, os.environ.get("NEWS_DUMP_MODELS", "").split(",")):
        model = TextEmbedding(name, cache_dir=cache)
        for kind, texts in (("title", [it["title"] for it in items]),
                            ("full", [f"{it['title']}. {it['summary'][:300]}" for it in items])):
            v = np.array(list(model.embed(texts, batch_size=64)), dtype=np.float32)
            v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
            blob["variants"][f"{name}|{kind}"] = {"dim": int(v.shape[1]), "vecs": base64.b64encode(v.astype(np.float16).tobytes()).decode()}
            log(f"   dumped {name} {kind}")
    print("NEWSDUMP:" + base64.b64encode(gzip.compress(json.dumps(blob).encode())).decode(), flush=True)


def _debug_pairs(items, sim, outlets, threshold):
    """Print cross-outlet pairs near the threshold so it can be tuned."""
    iu = np.triu_indices(len(items), 1)
    vals = sim[iu]
    mask = (vals > threshold - 0.1) & (vals < threshold + 0.1) & (outlets[iu[0]] != outlets[iu[1]])
    idx = np.argsort(-vals[mask])[:60]
    a, b, v = iu[0][mask][idx], iu[1][mask][idx], vals[mask][idx]
    log(f"--- pairs near threshold {threshold} ({embed.method}) ---")
    for i, j, s in zip(a, b, v):
        mark = "MERGE" if s >= threshold else "     "
        log(f"{s:.3f} {mark} [{items[i]['outlet']}] {items[i]['title'][:70]}  ||  [{items[j]['outlet']}] {items[j]['title'][:70]}")


# ---------------------------------------------------------------- state

class LostHistory(Exception):
    """The last build's stories couldn't be loaded. Publishing without them would wipe the page's
    older stories, so the build stops instead and the page that's already up stays."""


def load_previous(path: str | None) -> dict:
    """The last build's items.json: {"items": [...], "health": {...}}. Raises LostHistory if it
    should be there but can't be read (START_FRESH=1 skips that check, for a first build)."""
    if not path or os.environ.get("START_FRESH") == "1":
        return {"items": [], "health": {}}
    problem = ""
    for attempt in range(4):
        if attempt:
            time.sleep(RETRY_WAIT * attempt)
        try:
            if path.startswith("http"):
                r = http_get(path + f"?t={int(time.time())}")
                if r.status_code != 200:
                    problem = f"HTTP {r.status_code}"
                    log(f"   previous state: {problem} (try {attempt + 1})")
                    continue
                data = r.json()
            else:
                data = json.loads(Path(path).read_text())
            items = [it for it in data.get("items", []) if it.get("id") and it.get("title") and it.get("url")
                     and isinstance(it.get("time"), (int, float))]
            log(f"   loaded {len(items)} items from previous build")
            return {"items": items, "health": data.get("health") or {}, "charts": data.get("charts") or {}}
        except Exception as ex:  # noqa: BLE001
            problem = str(ex)
            log(f"   could not load previous state: {ex} (try {attempt + 1})")
    raise LostHistory(f"could not load the last build's stories from {path}: {problem}")


RETRY_WAIT = 10  # seconds; times the attempt number


def source_health(src: dict, res: dict, kept: int, dropped: int, old: dict, now: float, retention: float) -> dict:
    """What the Feeds tab says about a source beyond ok/failed: quiet, failing for a while, on its backup address."""
    dates = [e["published"] for e in res["entries"] if e["published"] and e["published"] <= now + 3600]
    newest = max(dates) if dates else (old.get("newest") if not res["ok"] else None)
    h = {"entries": len(res["entries"]), "newest": newest,
         "fails": 0 if res["ok"] else old.get("fails", 0) + 1,
         "last_ok": now if res["ok"] else old.get("last_ok"),
         "last_kept": now if kept else old.get("last_kept")}
    note = ""
    if not res["ok"]:
        if h["fails"] > 1:
            note = f"Failed {h['fails']} builds in a row" + (f"; last worked {_ago(now - h['last_ok']).replace(" old", " ago")}" if h["last_ok"] else "")
    elif not res["entries"]:
        note = "The feed loads but is empty"
    elif newest and now - newest > max(14 * 86400, retention):
        note = f"Quiet: newest post is {_ago(now - newest)}"
    elif not kept and dropped and dropped >= len(res["entries"]):
        note = f"All {dropped} posts filtered out by the rules"
    elif res.get("backup"):
        note = "Using a backup address"
    return h | {"note": note}


def _ago(secs: float) -> str:
    d = secs / 86400
    return f"{round(d)} days old" if d >= 2 else f"{round(secs / 3600)} hours old"


# ---------------------------------------------------------------- main build

def build(config_path: Path, out_dir: Path, previous: str | None) -> None:
    cfg = yaml.safe_load(config_path.read_text())
    sources = cfg["sources"]
    for i, s in enumerate(sources):
        s.setdefault("priority", i)
    reason = make_filter(cfg.get("filters", {}))
    selector = Selector(cfg, sources)
    review = load_review(ROOT / "review" / "decisions.json")
    always_drop = [re.compile(p, re.I) for p in cfg.get("always_drop_titles", [])]
    for s in sources:
        s["_exclude"] = _rx(s.get("exclude_titles"))
    now = time.time()
    default_ret = cfg.get("retention_hours", 72)
    sec_ret = {s["id"]: s.get("retention_hours", default_ret) * 3600 for s in cfg["sections"]}
    max_ret = max([*sec_ret.values(), *(s.get("retention_hours", 0) * 3600 for s in sources)])

    def expired(src: dict, t: float) -> bool:
        limit = src["retention_hours"] * 3600 if src.get("retention_hours") else sec_ret.get(src["section"], default_ret * 3600)
        return now - t > limit

    log(f"Fetching {len(sources)} feeds…")
    t0 = time.monotonic()
    # The Dashboard tab's sports, weather and markets (dashboard.py) download alongside the feeds.
    side = ThreadPoolExecutor(max_workers=2)
    dash_job = side.submit(_dashboard, now)
    cooler_job = side.submit(_cooler, now)  # the Water cooler tab (watercooler.py)
    previous_state = load_previous(previous)
    old_items = {o["id"]: o for o in previous_state["items"]}
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(fetch_source, sources))
    log(f"   feeds took {time.monotonic() - t0:.1f}s; slowest: " + ", ".join(
        f"{s['name']} {r['secs']:.1f}s" for s, r in sorted(zip(sources, results), key=lambda x: -x[1]["secs"])[:4]))

    status = []
    health: dict[str, dict] = {}
    filtered_log = []
    fresh: dict[str, dict] = {}
    seen_titles: set[tuple[str, str]] = set()  # (outlet, title): same story under two URLs
    for src, res in zip(sources, results):
        kept = dropped = 0
        for e in res["entries"]:
            if any(p.search(e["title"]) for p in always_drop):
                continue
            why = reason(e) if src.get("filter") else None
            if not why and src.get("only_authors"):
                au = e["author"].lower()
                if not any(n.lower() in au for n in src["only_authors"]):
                    why = f"author {e['author'] or 'unknown'} not in only_authors"
            if not why:
                for p in src.get("_exclude", []):
                    if p.search(e["title"]):
                        why = "exclude_titles"
                        break
            if why:
                dropped += 1
                filtered_log.append({"source": src["name"], "title": e["title"], "url": e["url"], "why": why})
                continue
            norm = normalize_url(e["url"])
            iid = item_id(norm)
            tkey = (src["outlet"], e["title"].lower())
            if tkey in seen_titles and iid not in fresh:
                continue
            seen_titles.add(tkey)
            t = e["published"]
            if not t or t > now + 3600:
                # Undated (or dated in the future): when we first saw it, not "now" again every build.
                t = old_items[iid]["time"] if iid in old_items else now
            if expired(src, t):
                continue
            front = e["rank"] < src.get("front_page_positions", 0)
            existing = fresh.get(iid)
            if existing and existing["priority"] <= src["priority"]:
                existing["front_page"] = existing.get("front_page") or front
                if front:
                    existing["front_rank"] = min(existing.get("front_rank") or 99, e["rank"] + 1)
                continue
            fresh[iid] = {
                "id": iid,
                "url": e["url"],
                "title": e["title"],
                "summary": e["summary"],
                "outlet": src["outlet"],
                "source": src["name"],
                "section": src["section"],
                "priority": src["priority"],
                "time": t,
                "author": e["author"],
                "front_page": front or bool(existing and existing.get("front_page")),
                "front_rank": e["rank"] + 1 if front else (existing or {}).get("front_rank"),
            }
            kept += 1
        status.append({
            "name": src["name"],
            "ok": res["ok"],
            "url": res["url"],
            "kept": kept,
            "filtered": dropped,
            "errors": res["errors"] if not res["ok"] else [],
        })
        limit = (src.get("retention_hours") or 0) * 3600 or sec_ret.get(src["section"], default_ret * 3600)
        health[src["name"]] = source_health(src, res, kept, dropped, previous_state["health"].get(src["name"], {}), now, limit)
        status[-1] |= {k: health[src["name"]][k] for k in ("entries", "newest", "note")}
        flag = "ok " if res["ok"] else "ERR"
        log(f"  [{flag}] {src['name']}: {kept} kept, {dropped} filtered ({res['secs']:.1f}s)" + ("" if res["ok"] else f"  {res['errors']}"))

    # Merge with the previous build so stories persist after they fall out of a feed.
    merged: dict[str, dict] = {}
    for old in previous_state["items"]:
        if now - old["time"] <= max_ret:
            merged[old["id"]] = old
    src_by_name = {s["name"]: s for s in sources}
    for iid, it in list(merged.items()):
        s = src_by_name.get(it.get("source"))
        if s is None:  # source removed from config
            del merged[iid]
            continue
        if s.get("filter") and reason({"url": it["url"], "title": it["title"], "tags": []}):
            del merged[iid]
            continue
        it["section"], it["outlet"], it["priority"] = s["section"], s["outlet"], s["priority"]
        if expired(s, it["time"]):
            del merged[iid]
    for iid, it in fresh.items():
        prev = merged.get(iid)
        it["first_seen"] = prev.get("first_seen", now) if prev else now
        # Once a story has been on NYT's front page, remember it.
        it["front_builds"] = (prev or {}).get("front_builds", 0) + (1 if it.get("front_rank") else 0)
        ranks = [x for x in (it.get("front_rank"), (prev or {}).get("front_best")) if x]
        it["front_best"] = min(ranks) if ranks else None
        it.pop("front_rank", None)
        it["front_page"] = it.get("front_page") or bool(prev and prev.get("front_page"))
        merged[iid] = it
    all_items = sorted(merged.values(), key=lambda x: -x["time"])
    # A sudden collapse means something broke (most feeds down, bad history), not a slow news day.
    if len(old_items) >= 100 and len(all_items) < len(old_items) / 2 and os.environ.get("START_FRESH") != "1":
        raise LostHistory(f"only {len(all_items)} stories, down from {len(old_items)} in the last build")

    held: list[dict] = []
    items = []
    for it in all_items:
        why = selector.held_reason(it, src_by_name[it["source"]])
        if why and src_by_name[it["source"]].get("companion_of"):
            continue  # a companion story never stands on its own, not even in Held back
        if why:
            held.append(_card([it], it["section"], now) | {"reason": why, "gated": True})
        else:
            items.append(it)
    log(f"{len(all_items)} stories in the window; {len(held)} held back as rumor/clickbait")

    for it in items:
        it["_alone"] = standalone(it, src_by_name[it["source"]])
        it["_comp"] = bool(src_by_name[it["source"]].get("companion_of"))
    log(f"{sum(it['_alone'] for it in items)} analysis stories kept on their own cards")
    threshold = cfg.get("similarity_threshold", 0.70)
    forced = {tuple(sorted(k.split("|"))): v["verdict"] for k, v in review["pairs"].items()}
    groups, borderline = cluster(items, threshold, cfg.get("merge_window_hours", 48),
                                 cfg.get("lexical_weight", 0.3), forced)
    section_order = [s["id"] for s in cfg["sections"]]
    clusters = []
    single_outlet_held = 0
    comp_attached = comp_skipped = 0
    for g in groups:
        members = sorted((items[i] for i in g), key=lambda x: (x["priority"], x["time"]))
        # Companion sources (Axios, Semafor: `companion_of`) only add their link to a story one of
        # the named outlets covered, and never make a story more likely to show.
        core = [m for m in members if not src_by_name[m["source"]].get("companion_of")]
        comps = [m for m in members if src_by_name[m["source"]].get("companion_of")]
        keep_comps = [c for c in comps if any(m["outlet"] in src_by_name[c["source"]]["companion_of"] for m in core)]
        comp_attached += len(keep_comps)
        for c in keep_comps:
            log(f"   + [{c['outlet']}] {c['title'][:70]}  ->  [{core[0]['outlet']}] {core[0]['title'][:70]}")
        comp_skipped += len(comps) - len(keep_comps)
        if not core:
            continue
        # The card goes in the section most of its links come from (ties: config order).
        sec_counts = Counter(m["section"] for m in core)
        section = min(sec_counts, key=lambda s: (-sec_counts[s], section_order.index(s) if s in section_order else 99))
        card = _card(core, section, now, keep_comps)
        signals = [selector.pass_signal(m, src_by_name[m["source"]]) for m in core]
        best = [m["front_best"] for m in core if m.get("front_best")]
        if best:
            card["front"] = {"best": min(best), "builds": max(m.get("front_builds", 0) for m in core)}
        # "gated" = only rule-gated sources, none by an allowed byline: open to Claude review.
        card["gated"] = all(src_by_name[m["source"]].get("gate") for m in core) and "byline" not in signals
        if len({m["outlet"] for m in core}) >= 2 or any(signals):
            card["signal"] = next((s for s in signals if s in VISIBLE_SIGNALS), "")
            clusters.append(card)
        else:
            held.append(card | {"reason": "one outlet, no importance signal"})
            single_outlet_held += 1
    log(f"   companion links (Axios, Semafor): {comp_attached} added to NYT/WaPo stories, {comp_skipped} skipped")
    clusters, held = apply_review(clusters, held, review)
    lines = storyline_names(clusters + held, ROOT / "review" / "storylines.json")
    clusters.sort(key=lambda c: -c["time"])
    held.sort(key=lambda c: -c["time"])
    emit_review_data(clusters, held, borderline, items, review, threshold, now)
    emit_card_index(clusters, held)
    multi = sum(1 for c in clusters if len(c["links"]) > 1)
    log(f"{len(clusters)} cards ({multi} with coverage from more than one link), similarity via {getattr(embed, 'method', 'n/a')}")
    log(f"{len(held)} held back ({single_outlet_held} single-outlet stories without an importance signal)")
    shown_by, held_by = Counter(), Counter()
    for c in clusters:
        for o in {l["outlet"] for l in c["links"]}:
            shown_by[o] += 1
    for c in held:
        held_by[c["links"][0]["outlet"]] += 1
    log("   per outlet (cards shown / held): " + ", ".join(
        f"{o} {shown_by[o]}/{held_by[o]}" for o in sorted(set(shown_by) | set(held_by), key=lambda o: -held_by[o])))
    for c in clusters:
        if c.get("signal"):
            log(f"   passed via {c['signal']}: [{c['links'][0]['outlet']}] {c['title'][:90]}")

    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        last_review = json.loads((ROOT / "review" / "decisions.json").read_text()).get("last_review", "")
        reviewed_at = calendar.timegm(time.strptime(last_review, "%Y-%m-%dT%H:%M:%SZ")) if last_review else 0
    except Exception:  # noqa: BLE001
        reviewed_at = 0
    page_data = {
        "generated": now,
        "reviewed": reviewed_at,
        "sections": cfg["sections"],
        "clusters": clusters,
        "held": held,
        "lines": lines,  # running stories (slug -> name) that cards on the page belong to
        "status": status,
        "filtered": filtered_log,
        # Brief-format outlets: their link arriving later doesn't make a read story unread.
        "companions": sorted({s["outlet"] for s in sources if s.get("companion_of")}),
    }
    dash = dash_job.result()
    cooler = _cooler_topics(cooler_job.result(), clusters, threshold, cfg)
    side.shutdown()
    if cooler:
        status += cooler.pop("status")
        page_data["cooler"] = cooler
    charts = keep_charts(dash, previous_state.get("charts") or {})
    if dash is not None:
        page_data["dash"] = dash
    template = (ROOT / "templates" / "index.html").read_text()
    payload = json.dumps(page_data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    (out_dir / "index.html").write_text(template.replace("/*__DATA__*/null", payload))
    (out_dir / "items.json").write_text(json.dumps({"generated": now, "items": all_items, "health": health, "charts": charts}, ensure_ascii=False))
    (out_dir / ".nojekyll").write_text("")
    # Tiny file the page's Fetch now button polls to know the new build is live.
    (out_dir / "version.json").write_text(json.dumps({"generated": now}))
    log(f"Wrote {out_dir / 'index.html'}")


def keep_charts(dash: dict | None, before: dict) -> dict:
    """Fill any price chart that failed this time from the last build; returns what to carry forward."""
    markets = (dash or {}).get("markets")
    if not markets:
        return before
    charts = before | {r: pts for r, pts in (markets.get("charts") or {}).items() if pts}
    kept = sorted(r for r in charts if not (markets.get("charts") or {}).get(r))
    if kept:
        log(f"   kept the last build's price chart for {', '.join(kept)}")
    markets["charts"] = charts
    return charts


def _dashboard(now: float) -> dict | None:
    """The Dashboard tab's sports, weather and markets. Never fatal to the news."""
    try:
        import dashboard
        t0 = time.monotonic()
        dash = dashboard.build_dashboard(ROOT / "dashboard.yaml", now)
        log(f"   dashboard took {time.monotonic() - t0:.1f}s")
        return dash
    except Exception as ex:  # noqa: BLE001
        log(f"dashboard failed: {ex!r}")
        return None


def _cooler(now: float) -> dict | None:
    """The Water cooler tab's downloads. Never fatal to the news."""
    try:
        import watercooler
        t0 = time.monotonic()
        data = watercooler.gather(ROOT / "watercooler.yaml", now, fetch_source, lambda url: item_id(normalize_url(url)))
        log(f"   water cooler took {time.monotonic() - t0:.1f}s")
        return data
    except Exception as ex:  # noqa: BLE001
        log(f"water cooler failed: {ex!r}")
        return None


def _cooler_topics(data: dict | None, cards: list[dict], threshold: float, cfg: dict) -> dict | None:
    """Merge the local stories several outlets covered. Kept apart from the news: no gate, no review."""
    if not data:
        return None
    try:
        import watercooler
        method = getattr(embed, "method", "n/a")
        watercooler.local_topics(data, lambda items: cluster(
            items, threshold, cfg.get("merge_window_hours", 48), cfg.get("lexical_weight", 0.3), quiet=True)[0], cards)
        embed.method = method
        return data
    except Exception as ex:  # noqa: BLE001
        log(f"water cooler failed: {ex!r}")
        return None


# ---------------------------------------------------------------- Claude review
#
# A scheduled Claude session (see REVIEW.md) reads the stories this build was
# unsure about from the build log (the REVIEWDATA line), and records verdicts in
# review/decisions.json, which the next build applies here.

def load_review(path: Path) -> dict:
    """Claude's verdicts (decisions.json) plus the reader's corrections (overrides.json)."""
    empty = {"reviewed": {}, "promote": {}, "demote": {}, "pairs": {}, "scores": {}, "lines": {}}
    out = dict(empty)
    try:
        data = json.loads(path.read_text())
        out = {k: data.get(k, {}) for k in empty}
    except FileNotFoundError:
        pass
    except Exception as ex:  # noqa: BLE001
        log(f"!! could not read {path}: {ex}")
    try:
        ov = json.loads((path.parent / "overrides.json").read_text())
    except FileNotFoundError:
        ov = {}
    except Exception as ex:  # noqa: BLE001
        log(f"!! could not read overrides.json: {ex}")
        ov = {}
    # Entries are {"note": ..., "added": ...}; plain strings are accepted too.
    for kind in ("keep", "hide"):
        out[kind] = {i: (v.get("note", "") if isinstance(v, dict) else str(v)) for i, v in ov.get(kind, {}).items()}
    return out


def apply_review(clusters: list[dict], held: list[dict], review: dict) -> tuple[list[dict], list[dict]]:
    """Apply Claude's promotions and demotions, then the reader's overrides on top.

    Cards get a `review` field ("promoted", "demoted", "kept by you", "hidden by
    you") and `review_why`, which the Promoted / Demoted tabs show.
    """
    promote, demote, keep, hide = review["promote"], review["demote"], review["keep"], review["hide"]

    def first(c, table):
        return next((l["id"] for l in c["links"] if l["id"] in table), None)

    out_clusters, out_held = [], []
    counts = Counter()
    for c in held:
        k, h, p = first(c, keep), first(c, hide), first(c, promote)
        base = {key: v for key, v in c.items() if key != "reason"}
        if p and h:
            out_held.append(c | {"reason": f"Hidden by you: {hide[h]}", "review": "hidden by you", "review_why": hide[h]})
            counts["hidden"] += 1
        elif k:
            out_clusters.append(base | {"signal": "Your pick", "review": "kept by you", "review_why": keep[k]})
            counts["kept"] += 1
        elif p:
            out_clusters.append(base | {"signal": "Claude pick", "review": "promoted", "review_why": promote[p].get("why", "")})
            counts["promoted"] += 1
        else:
            out_held.append(c)
    for c in clusters:
        k, h, d = first(c, keep), first(c, hide), first(c, demote)
        if h:
            out_held.append(c | {"reason": f"Hidden by you: {hide[h]}", "review": "hidden by you", "review_why": hide[h]})
            counts["hidden"] += 1
        elif d and c.get("gated") and not k:  # never demote sources you chose without a gate
            why = demote[d].get("why", "minor")
            out_held.append(c | {"reason": f"Claude review: {why}", "review": "demoted", "review_why": why})
            counts["demoted"] += 1
        elif d and k:
            out_clusters.append(c | {"review": "kept by you", "review_why": keep[k]})
            counts["kept"] += 1
        else:
            out_clusters.append(c)
    for c in out_clusters + out_held:
        ids = [l["id"] for l in c["links"]]
        found = [review["scores"][i]["score"] for i in ids if i in review["scores"]]
        if found:
            c["score"] = max(found)
        line = next((review["lines"][i]["line"] for i in ids if i in review["lines"]), None)
        if line:
            c["line"] = line
    log(f"   review applied: {counts['promoted']} promoted, {counts['demoted']} demoted, "
        f"{counts['kept']} kept by you, {counts['hidden']} hidden by you, {len(review['pairs'])} pair verdicts")
    return out_clusters, out_held


def storyline_names(cards: list[dict], path: Path) -> dict:
    """{slug: name} for the running stories on the page (review/storylines.json, written by the review)."""
    try:
        known = json.loads(path.read_text())
    except FileNotFoundError:
        known = {}
    except Exception as ex:  # noqa: BLE001
        log(f"!! could not read storylines.json: {ex}")
        known = {}
    used = {}
    for c in cards:
        if c.get("line") in known:
            used[c["line"]] = known[c["line"]]["name"]
        else:
            c.pop("line", None)
    return used


def emit_review_data(clusters, held, borderline, items, review, threshold, now) -> None:
    """Print one compressed REVIEWDATA line listing what the reviewer hasn't seen yet."""
    import base64
    import gzip

    seen = review["reviewed"]

    def known(link_id, status):
        # A story is settled once reviewed in its current place. If a second outlet moves it from
        # Held back to the page, it comes back for a score. (Entries from before scoring have no place.)
        v = seen.get(link_id)
        return bool(v) and (not isinstance(v, dict) or v.get("as") == status)

    def fresh(c, status):
        return not known(c["id"], status) or not all(l["id"] in seen for l in c["links"])

    def due(c):
        # Holding a Top Stories place on outlet count or a signal alone, never scored: ask for one.
        return not c.get("score") and now - c["time"] < 36 * 3600 and (c["outlets"] > 1 or c.get("signal"))

    def brief(c):
        out = {
            "ids": [l["id"] for l in c["links"]],
            "title": c["title"],
            "summary": c["summary"][:240],
            "outlets": sorted({l["outlet"] for l in c["links"]}),
            "section": c["section"],
            "age_hours": round((now - c["time"]) / 3600, 1),
        }
        for k in ("line", "score"):
            if c.get(k):
                out[k] = c[k]
        if c.get("front"):
            out["nyt_front_page"] = f"best position {c['front']['best']}, there for {c['front']['builds']} builds"
        return out

    day = [c for c in clusters if now - c.get("first_seen", 0) < 86400]
    news = [c for c in day if c["section"] == "news" and c.get("gated")]
    data = {
        "generated": now,
        # How full the page is right now, so the reviewer can weigh one more story against it.
        "page": {
            "news_stories_new_in_24h": len(news), "news_target_per_day": "10-15",
            "of_those_promoted_by_claude": sum(c.get("review") == "promoted" for c in news),
            "of_those_scored_3_or_4": sum(c.get("score", 0) >= 3 for c in news),
            "all_cards_on_page": len(clusters),
            "current_top": [{"title": c["title"], "score": c.get("score")} for c in
                            sorted((c for c in clusters if c.get("score", 0) >= 3 and now - c["time"] < 36 * 3600),
                                   key=lambda c: (-c["score"], -c["time"]))[:12]],
        },
        "held": [brief(c) | {"reason": c.get("reason", "")} for c in held if c.get("gated") and fresh(c, "held")],
        "shown": [brief(c) | {"signal": c.get("signal", "")} for c in clusters if c.get("gated") and (fresh(c, "shown") or due(c))],
        # Sources the reader chose in full: never demoted, but a score and a storyline still help.
        "chosen": [brief(c) | ({"needs_score": True} if due(c) else {}) for c in clusters
                   if not c.get("gated") and (due(c) or fresh(c, "shown") and now - c["time"] < 3 * 86400)],
        "pairs": [
            {
                "a": items[i]["id"], "a_outlet": items[i]["outlet"], "a_title": items[i]["title"],
                "b": items[j]["id"], "b_outlet": items[j]["outlet"], "b_title": items[j]["title"],
                "score": round(v, 3), "currently_merged": v >= threshold,
            }
            for i, j, v in borderline
        ],
    }
    log(f"   for review: {len(data['held'])} held, {len(data['shown'])} shown, {len(data['chosen'])} from chosen sources "
        f"({sum('needs_score' in c for c in data['chosen'])} need a score), "
        f"{len(data['pairs'])} borderline pairs; page: {data['page']['news_stories_new_in_24h']} news stories in 24h")
    blob = base64.b64encode(gzip.compress(json.dumps(data, ensure_ascii=False).encode())).decode()
    print("REVIEWDATA:" + blob, flush=True)


def emit_card_index(clusters: list[dict], held: list[dict]) -> None:
    """Print one compressed CARDINDEX line: every card's ids, title and status.

    tools/find_story.py reads it so a session can find a story's id by headline
    (for keep/hide overrides) without loading the published page.
    """
    import base64
    import gzip

    rows = [
        {"ids": [l["id"] for l in c["links"]], "title": c["title"], "outlets": sorted({l["outlet"] for l in c["links"]}),
         "status": status, "why": c.get("reason") or c.get("signal") or ""}
        for status, cards in (("shown", clusters), ("held", held)) for c in cards
    ]
    blob = base64.b64encode(gzip.compress(json.dumps(rows, ensure_ascii=False).encode())).decode()
    print("CARDINDEX:" + blob, flush=True)


def _card(members: list[dict], section: str, now: float, companions: list[dict] | None = None) -> dict:
    """One card on the page: a story and every outlet's link to it.

    `companions` (Axios, Semafor) put their link first, for a quick read, but the headline, summary and
    outlet count come from the outlets that reported the story.
    """
    lead = members[0]
    summary = lead["summary"] or next((m["summary"] for m in members if m["summary"]), "")
    everyone = sorted(members + (companions or []), key=lambda x: (x["priority"], x["time"]))
    return {
        "id": lead["id"],
        "title": lead["title"],
        "url": lead["url"],
        "summary": truncate(summary, 300),
        "section": section,
        "time": max(m["time"] for m in members),
        "first_time": min(m["time"] for m in members),
        "first_seen": min(m.get("first_seen", now) for m in members),
        "outlets": len({m["outlet"] for m in members}),
        "links": [
            {"id": m["id"], "url": m["url"], "outlet": m["outlet"], "title": m["title"], "time": m["time"]}
            for m in everyone
        ],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(ROOT / "sources.yaml"))
    ap.add_argument("--out", default=str(ROOT / "site"))
    ap.add_argument("--previous", default=os.environ.get("PREVIOUS_STATE"),
                    help="URL or path of the last build's items.json, so stories persist between runs")
    args = ap.parse_args()
    try:
        build(Path(args.config), Path(args.out), args.previous)
    except LostHistory as ex:
        # ::error:: shows on the run's summary page. Nothing is published; the current page stays up.
        print(f"::error::Build stopped to protect the page: {ex}. The page already online stays as it is. "
              "To rebuild from nothing on purpose, run this workflow with start_fresh ticked.", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
