#!/usr/bin/env python3
"""Data for the Water cooler tab: local talk, local teams, searches and weather warnings.
Settings live in watercooler.yaml. Public, keyless sources: local news feeds, ESPN's site API
(through dashboard.py), Google Trends and the National Weather Service.

gather() downloads everything while the main feeds load; local_topics() then sorts the local
stories, once build.py's similarity model is ready. Every part fails on its own.

    python3 watercooler.py     # fetch everything and print it (word-overlap merging, no model)
"""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import yaml

import dashboard
from dashboard import ESPN, UA, _try, _ts, fetch_json

ROOT = Path(__file__).resolve().parent


def log(*args):
    dashboard.log("[cooler]", *args)


def _rx(patterns) -> re.Pattern | None:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I) if patterns else None


def _names(words) -> re.Pattern | None:
    return re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b") if words else None


# ---------------------------------------------------------------- weather warnings

def alerts(spot: dict, now: float) -> list[dict]:
    raw = fetch_json(f"https://api.weather.gov/alerts/active?point={spot['latitude']},{spot['longitude']}")
    out = {}
    for f in raw.get("features") or []:
        p = f.get("properties") or {}
        end = _ts(p.get("ends") or p.get("expires"))
        if p.get("status") != "Actual" or not p.get("event") or (end and end < now):
            continue
        what = re.search(r"\*\s*WHAT\.*\s*(.+?)(?:\n\s*\n|\n\*|$)", p.get("description") or "", re.S)
        out.setdefault(p["event"], {"event": p["event"], "severity": p.get("severity") or "",
                                    "start": _ts(p.get("onset") or p.get("effective")), "end": end,
                                    "what": re.sub(r"\s+", " ", what.group(1)).strip()[:240] if what else ""})
    rank = {"Extreme": 0, "Severe": 1, "Moderate": 2}
    return sorted(out.values(), key=lambda a: (rank.get(a["severity"], 3), a["start"] or 0))


# ---------------------------------------------------------------- searches

def trend_items(xml: bytes, place: str) -> list[dict]:
    """Google Trends' feed: each search with its rough count and the news story behind it."""
    out = []
    for it in ET.fromstring(xml).iter("item"):
        def text(node, tag):
            el = node.find("{*}" + tag)
            return (el.text or "").strip() if el is not None else ""
        story = next((n for n in it.findall("{*}news_item") if text(n, "news_item_url").startswith("http")), None)
        n = re.sub(r"\D", "", text(it, "approx_traffic"))
        if it.findtext("title") and story is not None:
            out.append({"q": it.findtext("title").strip(), "n": int(n or 0), "place": place, "why": text(story, "news_item_title"),
                        "url": text(story, "news_item_url"), "outlet": text(story, "news_item_source")})
    return out


def trends(cfg: dict) -> list[dict]:
    def one(u):
        r = requests.get(u["url"], headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
        return sorted(trend_items(r.content, u["place"]), key=lambda t: -t["n"])
    drop, seen, lists = _rx(cfg.get("drop")), set(), []
    for u in cfg["urls"]:
        rows = []
        for t in _try(f"trends {u['place']}", one, u) or []:
            if t["q"].lower() not in seen and not (drop and drop.search(t["q"])):
                seen.add(t["q"].lower())
                rows.append(t)
        lists.append(rows)
    # Up to half from each later list, the rest from the first (Michigan).
    show = cfg.get("show", 8)
    later = [t for rows in lists[1:] for t in rows][: show // 2]
    return (lists[0][: show - len(later)] + later)[:show] if lists else []


# ---------------------------------------------------------------- teams

def won_share(league: dict, record: str) -> tuple[float | None, int]:
    """(share of games won, games played). A tie or an overtime loss counts half."""
    n = [int(x) for x in re.findall(r"\d+", record or "")]
    games = sum(n)
    if len(n) < 2 or not games:
        return None, games
    if league["path"].startswith("soccer"):  # wins-draws-losses
        w, half = n[0], n[1] if len(n) > 2 else 0
    elif len(n) == 4:  # PWHL: wins, overtime wins, overtime losses, losses
        w, half = n[0] + n[1], n[2]
    else:
        w, half = n[0], n[2] if len(n) > 2 else 0
    return (w + half / 2) / games, games


def rating(league: dict, record: str) -> tuple[str, float]:
    share, games = won_share(league, record)
    if share is None or games < 5:
        return "early", share or 0.0
    return ("good" if share >= league["good"] else "bad" if share <= league["bad"] else "ok"), share


def team_news(league: dict, tid: str, now: float) -> list[dict]:
    """ESPN's recent stories about this team, not league-wide pieces that mention it."""
    raw = fetch_json(f"{ESPN}/site/v2/sports/{league['path']}/news?team={tid}&limit=25")
    out = []
    for a in raw.get("articles") or []:
        about = {str(c.get("teamId")) for c in a.get("categories") or [] if c.get("type") == "team" and c.get("teamId")}
        t, url = _ts(a.get("published")), (((a.get("links") or {}).get("web") or {}).get("href") or "")
        if tid in about and len(about) <= 2 and t and now - t < 6 * 86400 and url.startswith("https://"):
            out.append({"title": a.get("headline") or "", "url": url, "outlet": "ESPN", "time": t})
    return sorted(out, key=lambda x: -x["time"])[:3]


def teams(cfg: dict, now: float) -> list[dict]:
    leagues = {lg["id"]: lg for lg in cfg["leagues"]}
    out = [t for t in (dashboard.sports({"leagues": cfg["leagues"], "teams": cfg["teams"]}, now) or {}).get("teams", [])]
    by_key = {(t["league"], str(t["espn"])): t for t in cfg["teams"]}
    majors = []
    for t in out:
        c, lg = by_key[(t["league"], t["espn"])], leagues[t["league"]]
        t["major"], t["sport"] = bool(c.get("major")), lg.get("name", "")
        t["rating"], t["share"] = rating(lg, t["record"])
        if t["major"]:
            majors.append(t)
    with ThreadPoolExecutor(4) as ex:
        for t, news in zip(majors, ex.map(lambda t: _try(f"news {t['full']}", team_news, leagues[t["league"]], t["id"], now), majors)):
            t["news"] = news or []
    return out


# ---------------------------------------------------------------- local stories

def local_items(cfg: dict, now: float, fetch_source, item_id) -> tuple[list[dict], list[dict]]:
    """(stories, one status row per feed for the Feeds tab)."""
    loc, names = cfg["local"], cfg.get("outlet_names") or {}
    drop, tags = _rx(loc.get("drop_titles")), {t.lower() for t in loc.get("drop_tags") or []}
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(fetch_source, cfg["feeds"]))
    items, seen, status = [], set(), []
    for src, res in zip(cfg["feeds"], got):
        kept = 0
        for e in res["entries"]:
            outlet = names.get(e.get("via") or "", e.get("via")) if src.get("google_news") else src["outlet"]
            outlet = outlet or src["outlet"]
            t, key = e["published"], (outlet, e["title"].lower())
            if not t or t > now + 3600 or now - t > loc["hours"] * 3600 or key in seen:
                continue
            if (drop and drop.search(e["title"])) or tags & {x.lower() for x in e["tags"]}:
                continue
            seen.add(key)
            kept += 1
            items.append({"id": item_id(e["url"]), "title": e["title"], "summary": e["summary"], "url": e["url"],
                          "outlet": outlet, "time": t, "tags": e["tags"]})
        dates = [e["published"] for e in res["entries"] if e["published"]]
        status.append({"name": f"Water cooler: {src['name']}", "ok": res["ok"], "url": res["url"], "kept": kept,
                       "filtered": 0, "errors": [] if res["ok"] else res["errors"], "entries": len(res["entries"]),
                       "newest": max(dates, default=None), "note": ""})
        log(f"{src['name']}: {'ok' if res['ok'] else 'FAILED ' + str(res['errors'])[:200]}, {kept} of {len(res['entries'])} kept")
    return items, status


def local_topics(cooler: dict, group) -> None:
    """Sort the local stories into talked about, nearby and things to do, and hand team headlines
    to their teams. `group(items)` returns lists of indexes: the stories that are the same."""
    cfg, items = cooler.pop("_cfg"), cooler.pop("_items")
    loc = cfg["local"]
    routine, todo = _rx(loc.get("routine_titles")), _rx(loc.get("to_do_titles"))
    closest, towns = _names(loc["closest"]), _names([*loc["closest"], *loc["towns"]])
    owners = [(t, _names(c["words"])) for c in cfg["sports"]["teams"] if c.get("words")
              for t in cooler.get("teams") or [] if (t["league"], t["espn"]) == (c["league"], str(c["espn"]))]
    talked, nearby, to_do = [], [], []
    for g in group(items) if items else []:
        ms = sorted((items[i] for i in g), key=lambda m: m["time"])
        links = list({m["outlet"]: m for m in ms}.values())  # one link per outlet, its newest story
        lead = max(ms, key=lambda m: (bool(m["summary"]), m["time"]))
        c = {"title": lead["title"], "url": lead["url"], "summary": lead["summary"][:200], "time": ms[-1]["time"],
             "links": [{"outlet": m["outlet"], "url": m["url"]} for m in links]}
        titles = " | ".join(m["title"] for m in ms)
        owner = next((t for t, rx in owners if rx.search(titles)), None)
        if owner is not None:
            owner.setdefault("news", []).append({"title": c["title"], "url": c["url"], "outlet": lead["outlet"], "time": c["time"]})
            continue
        if routine and routine.search(titles) and len(links) < loc["routine_needs"]:
            continue
        where = " ".join([titles, *(x for m in ms for x in [m["summary"], *m["tags"]])])
        hit = closest.search(where) or towns.search(where)
        c["town"] = hit.group(1) if hit else ""
        if todo and todo.search(titles):
            to_do.append(c)
        elif len(links) >= 2:
            talked.append(c)
        elif hit:
            nearby.append(c | {"_near": bool(closest.search(where))})
    talked.sort(key=lambda c: (-len(c["links"]), -c["time"]))
    nearby.sort(key=lambda c: (not c.pop("_near"), -c["time"]))
    to_do.sort(key=lambda c: (-len(c["links"]), -c["time"]))
    cooler["local"] = {"talked": talked[: loc["talked_about"]], "nearby": nearby[: loc["nearby"]], "to_do": to_do[: loc["to_do"]]}
    for t in cooler.get("teams") or []:
        if t.get("news"):
            # ESPN's stories first, then local ones to fill up to three.
            t["news"] = sorted(t["news"], key=lambda n: (n["outlet"] != "ESPN", -n["time"]))[:3]
    log(f"local: {len(items)} stories -> {len(talked)} talked about, {len(nearby)} nearby, {len(to_do)} to do")


# ---------------------------------------------------------------- all

def gather(path: Path, now: float, fetch_source, item_id) -> dict:
    cfg = yaml.safe_load(path.read_text())
    spot = yaml.safe_load((path.parent / "dashboard.yaml").read_text())["weather"]
    with ThreadPoolExecutor(4) as ex:
        jobs = {"teams": ex.submit(_try, "cooler teams", teams, cfg["sports"], now),
                "trends": ex.submit(_try, "cooler trends", trends, cfg["trends"]),
                "alerts": ex.submit(_try, "cooler alerts", alerts, spot, now) if cfg.get("alerts") else None}
        items, status = _try("cooler local", local_items, cfg, now, fetch_source, item_id) or ([], [])
        out = {k: (f.result() if f else None) or [] for k, f in jobs.items()}
    for t in out["teams"]:
        last = t["last"]
        log(f"{t['league']:4s} {t['full']:28s} {t['record']:9s} {t['rating']:5s} streak={t['streak']} "
            f"last={last and (last['res'] + ' ' + last['opp_name'])} next={t['next'] and t['next']['opp_name']} "
            f"{'in season' if t['in_season'] else 'off'} news={len(t.get('news', []))}")
    log(f"{len(out['trends'])} searches, warnings: {[a['event'] for a in out['alerts']]}")
    return out | {"status": status, "_cfg": cfg, "_items": items}


if __name__ == "__main__":
    import os
    os.environ["NEWS_TFIDF_ONLY"] = "1"
    import build
    data = gather(ROOT / "watercooler.yaml", time.time(), build.fetch_source, build.item_id)
    local_topics(data, lambda items: build.cluster(items, 0.70, 48)[0])
    print("COOLERJSON " + json.dumps(data, ensure_ascii=False, separators=(",", ":")))
