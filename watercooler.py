#!/usr/bin/env python3
"""Data for the Water cooler tab: local talk, local teams, big national sports, searches and weather warnings.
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
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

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
            out.append({"title": a.get("headline") or "", "url": url, "outlet": "ESPN", "time": t, "summary": a.get("description") or ""})
    return out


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


# ---------------------------------------------------------------- big in sports

def playoff_game(lg: dict, ev: dict) -> dict | None:
    """One ESPN scoreboard event, if it's a playoff game of this league (not another bowl or an all-star game)."""
    comp = (ev.get("competitions") or [{}])[0]
    head = " ".join(n.get("headline") or "" for n in comp.get("notes") or []).strip()
    sides = {c.get("homeAway"): c for c in comp.get("competitors") or []}
    t = _ts(ev.get("date"))
    if (ev.get("season") or {}).get("type") not in (3, 5) or not t or not {"home", "away"} <= set(sides):
        return None
    if re.search(r"Pro Bowl|All-Star", f"{head} {ev.get('name')}") or (lg.get("only") and not re.search(lg["only"], head)):
        return None
    status = ev.get("status") or comp.get("status") or {}
    state = (status.get("type") or {}).get("state") or "pre"

    def side(c):
        team, rank = c.get("team") or {}, (c.get("curatedRank") or {}).get("current")
        name = team.get("location") if lg.get("college") else team.get("name") or team.get("displayName")
        return {"name": "" if (name or "TBD") == "TBD" else name, "seed": rank if lg.get("college") and rank and rank < 26 else None,
                "score": c.get("score") if state != "pre" else None, "won": bool(c.get("winner"))}
    round_ = re.sub(r"\s+(presented|pres\.) by .*$", "", re.sub(lg["only"], "", head) if lg.get("only") else head, flags=re.I)
    link = next((x["href"] for x in ev.get("links") or [] if str(x.get("href", "")).startswith("https://")), "")
    return {"t": t, "tbd": comp.get("timeValid") is False, "state": state, "detail": (status.get("type") or {}).get("shortDetail") or "",
            "off": (status.get("type") or {}).get("name") in ("STATUS_POSTPONED", "STATUS_CANCELED"),
            "round": round_.strip(" -–"), "away": side(sides["away"]), "home": side(sides["home"]), "tv": comp.get("broadcast") or "",
            "series": (comp.get("series") or {}).get("summary") or "", "url": link}


def playoffs(cfg: dict, now: float) -> list[dict]:
    """Leagues whose playoffs are on, with the games from yesterday through the next `days` days."""
    today = datetime.fromtimestamp(now, ZoneInfo("America/New_York")).date()  # ESPN's days are Eastern

    def board(lg, day=None):
        q = [f"dates={day:%Y%m%d}&limit=200"] if day else []
        q += [f"groups={lg['groups']}"] if day and lg.get("groups") else []
        return fetch_json(f"{ESPN}/site/v2/sports/{lg['path']}/scoreboard" + ("?" + "&".join(q) if q else ""))

    def one(lg):
        season = (((board(lg).get("leagues") or [{}])[0].get("season") or {}).get("type") or {}).get("type")
        if season not in (3, 5):  # 3 = postseason, 5 = the NBA's play-in
            return None
        with ThreadPoolExecutor(4) as ex:
            days = list(ex.map(lambda n: _try(f"playoffs {lg['name']}", board, lg, today + timedelta(days=n)), range(-1, cfg["days"] + 1)))
        games = {ev["id"]: playoff_game(lg, ev) for d in days if d for ev in d.get("events") or []}
        games = sorted((g for g in games.values() if g and not g["off"]), key=lambda g: g["t"])
        return {"name": lg["name"], "games": games} if games else None
    with ThreadPoolExecutor(4) as ex:
        return [p for p in ex.map(lambda lg: _try(f"playoffs {lg['name']}", one, lg), cfg["playoffs"]) if p]


def coming_up(cfg: dict, now: float) -> list[dict]:
    """The dated events in watercooler.yaml that aren't over. The page picks the ones to show."""
    today = f"{datetime.fromtimestamp(now, ZoneInfo('America/New_York')):%Y-%m-%d}"
    out = sorted(({k: str(v) for k, v in e.items()} for e in cfg["events"] if str(e.get("end", e["start"])) >= today), key=lambda e: e["start"])
    if len(out) < cfg["show"]:
        log(f"WARNING: only {len(out)} events left in watercooler.yaml's big_sports list: add the next ones")
    return out


def big_sports(cfg: dict, now: float) -> dict:
    return {"playoffs": _try("cooler playoffs", playoffs, cfg, now) or [], "events": _try("cooler events", coming_up, cfg, now) or [], "news": []}


def sports_headlines(items: list[dict], group, cfg: dict, ours: list) -> list[dict]:
    """National sports news that something happened in (`news_titles`), most outlets first. Our own teams have their panel."""
    big, out = _rx(cfg["news_titles"]), []
    items = [i for i in items if big.search(i["title"])]
    for g in group(items) if items else []:
        ms = sorted((items[i] for i in g), key=lambda m: -m["time"])
        links = list({m["outlet"]: m for m in reversed(ms)}.values())
        if any(rx.search(m["title"]) for m in ms for rx in ours):
            continue
        lead = min(ms, key=lambda m: len(m["title"]))  # the shortest headline is usually the plainest
        links.sort(key=lambda m: m["outlet"] != lead["outlet"])
        out.append({"title": lead["title"], "url": lead["url"], "summary": "", "time": ms[0]["time"],
                    "links": [{"outlet": m["outlet"], "url": lead["url"] if m["outlet"] == lead["outlet"] else m["url"]} for m in links][:4], "n": len(links)})
    return sorted(out, key=lambda c: (-c["n"], -c["time"]))[: cfg["news"]]


# ---------------------------------------------------------------- local stories

def local_items(cfg: dict, now: float, fetch_source, item_id) -> tuple[list[dict], list[dict]]:
    """(stories, one status row per feed for the Feeds tab)."""
    loc, names = cfg["local"], cfg.get("outlet_names") or {}
    drop, tags = _rx(loc.get("drop_titles")), {t.lower() for t in loc.get("drop_tags") or []}
    sport_drop, big_drop = _rx(cfg["sports"].get("drop_titles")), _rx(cfg["big_sports"].get("drop_titles"))
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(fetch_source, cfg["feeds"]))
    items, seen, status = [], set(), []
    for src, res in zip(cfg["feeds"], got):
        kept = 0
        for e in res["entries"]:
            outlet = names.get(e.get("via") or "", e.get("via")) if src.get("google_news") else src["outlet"]
            outlet = outlet or src["outlet"]
            if e.get("via"):  # some headlines carry the outlet's name twice
                e["title"] = re.sub(rf"\s+[-–|]\s+({'|'.join(map(re.escape, [e['via'], *names]))})$", "", e["title"])
            t, key = e["published"], (outlet, e["title"].lower())
            hours = cfg["big_sports"]["news_hours"] if src.get("national") else cfg["sports"]["news_hours"] if src.get("sports") else loc["hours"]
            if not t or t > now + 3600 or now - t > hours * 3600 or key in seen:
                continue
            if src.get("only_outlets") and outlet not in src["only_outlets"]:
                continue
            if src.get("sports") and sport_drop and sport_drop.search(e["title"]):
                continue
            if src.get("national") and big_drop and big_drop.search(e["title"]):
                continue
            if (drop and drop.search(e["title"])) or tags & {x.lower() for x in e["tags"]}:
                continue
            seen.add(key)
            kept += 1
            items.append({"id": item_id(e["url"]), "title": e["title"], "summary": e["summary"], "url": e["url"],
                          "outlet": outlet, "time": t, "tags": e["tags"], "sports": bool(src.get("sports"))}
                         | ({"national": True} if src.get("national") else {}))
        dates = [e["published"] for e in res["entries"] if e["published"]]
        status.append({"name": f"Water cooler: {src['name']}", "ok": res["ok"], "url": res["url"], "kept": kept,
                       "filtered": 0, "errors": [] if res["ok"] else res["errors"], "entries": len(res["entries"]),
                       "newest": max(dates, default=None), "note": ""})
        log(f"{src['name']}: {'ok' if res['ok'] else 'FAILED ' + str(res['errors'])[:200]}, {kept} of {len(res['entries'])} kept")
    return items, status


def local_topics(cooler: dict, group, page_cards: list[dict] = ()) -> None:
    """Sort the stories into talked about, nearby, things to do and team headlines.
    `group(items)` returns lists of indexes: the stories that are the same. `page_cards` are the
    stories on the rest of the page, for the ones about our teams (baseball, mostly)."""
    cfg, items = cooler.pop("_cfg"), cooler.pop("_items")
    loc, sp, teams = cfg["local"], cfg["sports"], cooler.get("teams") or []
    routine, todo = _rx(loc.get("routine_titles")), _rx(loc.get("to_do_titles"))
    closest, towns = _names(loc["closest"]), _names([*loc["closest"], *loc["towns"]])
    college, sport_drop = re.compile(sp["college_titles"]), _rx(sp.get("drop_titles"))
    owners = [(t, _names(c["words"])) for c in sp["teams"] if c.get("words")
              for t in teams if (t["league"], t["espn"]) == (c["league"], str(c["espn"]))]
    now = cooler["at"]
    national, items = [i for i in items if i.get("national")], [i for i in items if not i.get("national")]
    if cooler.get("big"):
        cooler["big"]["news"] = _try("cooler sports headlines", sports_headlines, national, group, cfg["big_sports"], [rx for _, rx in owners]) or []
    for k, t in enumerate(teams):
        items += [n | {"tags": [], "sports": True, "team": k} for n in t.pop("news", [])
                  if not (sport_drop and sport_drop.search(n["title"]))]
    for c in page_cards:
        if now - c["time"] < sp["news_hours"] * 3600 and any(rx.search(c["title"]) for _, rx in owners):
            outlet = next((l["outlet"] for l in c["links"] if l["url"] == c["url"]), c["links"][0]["outlet"])
            items.append({"title": c["title"], "summary": c["summary"], "url": c["url"], "outlet": outlet,
                          "time": c["time"], "tags": [], "sports": True})
    talked, nearby, to_do, campus = [], [], [], []
    biggest = lambda c: (-len(c["links"]), -c["time"])  # noqa: E731
    for g in group(items) if items else []:
        ms = sorted((items[i] for i in g), key=lambda m: m["time"])
        links = list({m["outlet"]: m for m in ms}.values())  # one link per outlet, its newest story
        lead = max(ms, key=lambda m: (bool(m["summary"]), m["time"]))
        links.sort(key=lambda m: m is not lead)
        c = {"title": lead["title"], "url": lead["url"], "summary": lead["summary"][:200], "time": ms[-1]["time"],
             "links": [{"outlet": m["outlet"], "url": m["url"]} for m in links]}
        titles = " | ".join(m["title"] for m in ms)
        tagged = next((m["team"] for m in ms if "team" in m), None)
        # Two teams in one headline ("Tigers, Red Wings help..."): it's about neither in particular.
        named = [t for t, rx in owners if rx.search(titles)]
        owner = teams[tagged] if tagged is not None else named[0] if len(named) == 1 else None
        if owner is not None:
            owner.setdefault("news", []).append(c)
            continue
        if college.search(titles):
            campus.append(c)
            continue
        if named or all(m.get("sports") for m in ms):
            continue
        if routine and routine.search(titles) and len(links) < loc["routine_needs"]:
            continue
        where = " ".join([titles, *(x for m in ms for x in [m["summary"], *m["tags"]])])
        hit = closest.search(where) or towns.search(where)
        c["town"] = hit.group(1) if hit else ""
        if todo and todo.search(titles):
            to_do.append(c)
        else:
            if len(links) >= 2:
                talked.append(c)
            if hit:
                nearby.append((not closest.search(where), *biggest(c), c))
    for t in teams:
        t["news"] = sorted(t.get("news") or [], key=biggest)[:3]
    talked = sorted(talked, key=biggest)[: loc["talked_about"]]
    # A nearby story that bigger ones crowded out of that list still belongs here.
    nearby = [c for *_, c in sorted(nearby, key=lambda n: n[:3]) if c not in talked]
    cooler["local"] = {"talked": talked, "nearby": nearby[: loc["nearby"]],
                       "to_do": sorted(to_do, key=biggest)[: loc["to_do"]]}
    cooler["campus"] = sorted(campus, key=biggest)[: sp["college_news"]]
    log(f"local: {len(items)} stories -> {len(talked)} talked about, {len(nearby)} nearby, {len(to_do)} to do, {len(campus)} college")


# ---------------------------------------------------------------- all

def gather(path: Path, now: float, fetch_source, item_id) -> dict:
    cfg = yaml.safe_load(path.read_text())
    spot = yaml.safe_load((path.parent / "dashboard.yaml").read_text())["weather"]
    with ThreadPoolExecutor(4) as ex:
        jobs = {"teams": ex.submit(_try, "cooler teams", teams, cfg["sports"], now),
                "big": ex.submit(_try, "cooler big sports", big_sports, cfg["big_sports"], now),
                "trends": ex.submit(_try, "cooler trends", trends, cfg["trends"]),
                "alerts": ex.submit(_try, "cooler alerts", alerts, spot, now) if cfg.get("alerts") else None}
        items, status = _try("cooler local", local_items, cfg, now, fetch_source, item_id) or ([], [])
        out = {k: (f.result() if f else None) or [] for k, f in jobs.items()}
    for t in out["teams"]:
        last = t["last"]
        log(f"{t['league']:4s} {t['full']:28s} {t['record']:9s} {t['rating']:5s} streak={t['streak']} "
            f"last={last and (last['res'] + ' ' + last['opp_name'])} next={t['next'] and t['next']['opp_name']} "
            f"{'in season' if t['in_season'] else 'off'} news={len(t.get('news', []))}")
    for p in (out["big"] or {}).get("playoffs", []):
        log(f"playoffs on: {p['name']}, {len(p['games'])} games")
    log(f"{len(out['trends'])} searches, warnings: {[a['event'] for a in out['alerts']]}")
    return out | {"at": now, "status": status, "_cfg": cfg, "_items": items}


if __name__ == "__main__":
    import os
    os.environ["NEWS_TFIDF_ONLY"] = "1"
    import build
    data = gather(ROOT / "watercooler.yaml", time.time(), build.fetch_source, build.item_id)
    local_topics(data, lambda items: build.cluster(items, 0.70, 48)[0])
    print("COOLERJSON " + json.dumps(data, ensure_ascii=False, separators=(",", ":")))
