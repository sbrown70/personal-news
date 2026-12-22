#!/usr/bin/env python3
"""Gather everything the morning briefing needs into brief/input.json (never committed).

    python3 tools/brief_data.py

It downloads the published page, reads the reader's private repo (what they follow), and matches the
open outlets' feeds (briefing.yaml) against the page's stories, so each story lists the free articles
about it that you can read in full. Needs the "personal-news" cloud environment.
"""
import html
import json
import math
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

import state_repo as sr

PAGE = "https://sbrown70.github.io/personal-news/"
AGENT = "daily-brief/1.0"
STOP = set("""a an the and or but of to in on for with at by from as is are was were be been it its this that these those he she
they we you his her their our your not no will would can could has have had do does did about after before over under into out up
down new more most than then so if what who how why when where which says said say just also amid year years day week first last""".split())


def get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower().replace("’", "'").replace("u.s.", "us").replace("a.i.", "ai").replace("'s", "")):
        if w not in STOP and (len(w) > 2 or w in ("ai", "us", "uk", "eu", "un", "gm")):
            out.append(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def read_feed(feed: dict) -> list[dict]:
    try:
        root = ET.fromstring(get(feed["url"]))
    except Exception as ex:  # noqa: BLE001
        print(f"   !! {feed['outlet']}: {ex}")
        return []
    out = []
    for it in root.iter("item"):
        text = lambda tag: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(it.findtext(tag) or ""))).strip()  # noqa: E731
        link = text("link")
        try:
            t = parsedate_to_datetime(text("pubDate")).timestamp()
        except Exception:  # noqa: BLE001
            t = time.time()
        if text("title") and link.startswith("http") and time.time() - t < 4 * 86400:
            out.append({"outlet": feed["outlet"], "title": text("title"), "url": link, "time": t, "summary": text("description")[:300]})
    return out


class Matcher:
    """Finds the articles closest to a story by shared, rare words. Headline words count double."""

    def __init__(self, arts: list[dict], others: list[str]):
        self.arts = arts
        docs = [set(words(a["title"] + " " + a["summary"])) for a in arts] + [set(words(o)) for o in others]
        df = Counter(w for d in docs for w in d)
        self.idf = lambda w: math.log((1 + len(docs)) / (1 + df.get(w, 0)))
        self.vecs = [self.vec(a["title"], a["summary"]) for a in arts]

    def vec(self, title: str, summary: str) -> dict:
        c = Counter(words(title) * 2 + words(summary[:300]))
        v = {w: (1 + math.log(n)) * self.idf(w) for w, n in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        return {w: x / norm for w, x in v.items()}

    def best(self, title: str, summary: str, floor: float, limit: int) -> list[dict]:
        v = self.vec(title, summary)
        hits = sorted(((sum(x * o.get(w, 0) for w, x in v.items()), i) for i, o in enumerate(self.vecs)), reverse=True)
        out, seen = [], set()
        for score, i in hits:
            a = self.arts[i]
            if score < floor or len(out) >= limit:
                break
            if a["url"] not in seen:
                seen.add(a["url"])
                out.append({"outlet": a["outlet"], "title": a["title"], "url": a["url"], "match": round(score, 2),
                            "age_hours": round((time.time() - a["time"]) / 3600)})
        return out


def main() -> None:
    import yaml
    sr.pull()
    now = time.time()
    page = get(PAGE + f"?t={int(now)}").decode()
    data = json.loads(re.search(r"const DATA = (.*?);\n", page).group(1))
    feeds = yaml.safe_load((sr.ROOT / "briefing.yaml").read_text())["feeds"]
    with ThreadPoolExecutor(8) as pool:
        arts = [a for batch in pool.map(read_feed, feeds) for a in batch]
    arts = list({a["url"]: a for a in arts}.values())
    cards = data["clusters"]
    m = Matcher(arts, [c["title"] + " " + c["summary"] for c in cards])

    def story(c: dict) -> dict:
        out = {"id": c["id"], "title": c["title"], "summary": c["summary"], "section": c["section"],
               "score": c.get("score"), "outlets": c["outlets"], "signal": c.get("signal", ""),
               "age_hours": round((now - c["time"]) / 3600), "links": [{"outlet": l["outlet"], "url": l["url"]} for l in c["links"]],
               "readable": m.best(c["title"], c["summary"], 0.24, 3)}
        if c.get("line"):
            out["line"] = c["line"]
        return out

    recent = [c for c in cards if now - max(c["time"], c.get("first_seen", 0)) < 30 * 3600]
    recent.sort(key=lambda c: (-(c.get("score") or (2.5 if c["outlets"] >= 2 or c.get("signal") else 2)), -c["outlets"], -c["time"]))

    state, following = sr.load("state.json", {}), sr.load("following.json", {}).get("threads", {})
    follows = []
    for fid, f in sorted(state.get("follows", {}).items(), key=lambda kv: kv[1]["t"]):
        th = following.get(fid, {})
        want = set(words(f["name"]))
        about = f["name"] + " " + " ".join(s["title"] for s in f.get("seeds", []))
        hits = [c for c in cards if (f.get("line") and c.get("line") == f["line"])
                or (want and want <= set(words(c["title"] + " " + c["summary"])))]
        follows.append({
            "fid": fid, "name": f["name"], "line": f.get("line", ""),
            "following_since": time.strftime("%Y-%m-%d", time.localtime(f["t"])),
            "started_from": f.get("seeds", []),
            "stands_now": th.get("stands", ""), "next": th.get("next", ""),
            "timeline_so_far": [{"date": e["date"], "text": e["text"]} for e in th.get("events", [])[-12:]],
            "page_stories": [story(c) for c in sorted(hits, key=lambda c: -c["time"])[:12]],
            "readable": m.best(about, "", 0.2, 5),
        })

    proposals = sr.load("proposals.json", {}).get("items", [])
    answers = state.get("answers", {})
    out = {
        "generated": now, "page_built": data["generated"], "minutes_old": round((now - data["generated"]) / 60),
        "today": time.strftime("%A, %B %-d, %Y"),
        "stories": [story(c) for c in recent[:60]],
        "following": follows,
        "running_stories": data.get("lines", {}),
        "other_readable": [{"outlet": a["outlet"], "title": a["title"], "url": a["url"]} for a in
                           sorted(arts, key=lambda a: -a["time"]) if now - a["time"] < 86400][:80],
        "accepted_proposals": [p for p in proposals if not p.get("done") and answers.get(p["id"], {}).get("yes") is True],
        "declined_proposals": [p for p in proposals if answers.get(p["id"], {}).get("yes") is False],
    }
    (sr.ROOT / "brief").mkdir(exist_ok=True)
    (sr.ROOT / "brief" / "input.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    top = out["stories"][:15]
    print(f"Page built {out['minutes_old']} min ago. {len(out['stories'])} recent stories, {len(arts)} readable articles; "
          f"{sum(bool(s['readable']) for s in top)} of the top {len(top)} have a readable match. Following {len(follows)}. -> brief/input.json")
    for s in top:
        print(f"  {s['score'] or '-'}  {s['title'][:80]}" + "".join(f"\n        {r['match']} {r['outlet']}: {r['title'][:70]}" for r in s["readable"][:2]))
    if out["accepted_proposals"]:
        print(f"{len(out['accepted_proposals'])} accepted proposal(s) to apply (see BRIEFING.md, Sundays).")


if __name__ == "__main__":
    sys.exit(main())
