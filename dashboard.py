#!/usr/bin/env python3
"""Data for the Dashboard tab: sports, weather and markets. Settings live in dashboard.yaml.

All sources are public and need no key:
  * Sports: ESPN's site API on site.web.api.espn.com (site.api.espn.com refuses GitHub's
    servers). Team schedules give record, standing and results; league standings give
    games back and ESPN's MLB playoff odds; the NFL Football Power Index gives NFL odds.
  * Weather: Open-Meteo. The browser refreshes it live; the copy saved here is the fallback.
  * Markets: CNBC's quote and chart services (live in the browser too), and Yahoo Finance
    for the year-start price behind YTD.

Every part fails on its own: a dead source leaves its panel empty and logs a [dash] line,
and never stops the news build.

    python3 dashboard.py     # fetch everything and print a summary plus a DASHJSON line
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

import requests
import yaml

ROOT = Path(__file__).resolve().parent
UA = "Mozilla/5.0 (compatible; personal-news-aggregator/1.0)"
ESPN = "https://site.web.api.espn.com/apis"
IN_SEASON_DAYS = 21  # a game within this many days either way means the team is in season


def log(*args):
    print("[dash]", *args, file=sys.stderr, flush=True)


def fetch_json(url: str, tries: int = 2, timeout: int = 20):
    for n in range(tries):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except (requests.Timeout, requests.ConnectionError):
            if n == tries - 1:
                raise
            time.sleep(2)


def _try(what: str, fn, *args):
    try:
        return fn(*args)
    except Exception as ex:  # noqa: BLE001
        log(f"{what} failed: {ex!r}"[:300])
        return None


def _ts(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


# ---------------------------------------------------------------- weather

def weather_url(w: dict) -> str:
    params = {
        "latitude": w["latitude"], "longitude": w["longitude"], "timezone": w.get("timezone", "auto"),
        "current": "temperature_2m,apparent_temperature,weather_code,is_day,cloud_cover,wind_speed_10m",
        "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,cloud_cover",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                 "wind_speed_10m_max,wind_gusts_10m_max,sunrise,sunset",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timeformat": "unixtime", "forecast_days": 8,
    }
    return "https://api.open-meteo.com/v1/forecast?" + urlencode(params, safe=",/")


def weather(cfg: dict) -> dict:
    url = weather_url(cfg)
    # Open-Meteo is sometimes slow to answer GitHub's servers; the page fetches it live anyway.
    return {"place": cfg.get("place", ""), "url": url, "data": _try("weather", fetch_json, url, 3, 30)}


# ---------------------------------------------------------------- markets

CNBC_QUOTE = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols={}"
              "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json")
CNBC_CHART = "https://ts-api.cnbc.com/harmony/app/charts/{}.json?symbol={}"
YAHOO_YTD = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=ytd&interval=1d"
QUOTE_KEYS = ("symbol", "name", "last", "change", "change_pct", "previous_day_closing",
              "curmktstatus", "last_timedate", "last_time")
RANGES = ("1D", "5D", "1M", "1Y", "5Y")  # the page cuts its 1D view (latest session) from 1D or 5D


# CNBC sends more history than a range's name says (its 1M reply holds a year), so keep only
# the window itself. The page applies the same windows to the charts it fetches live.
WINDOW_DAYS = {"5D": 7, "1M": 31, "1Y": 366, "5Y": 5 * 366}


def bars(raw: dict, rng: str, limit: int = 400) -> list:
    """CNBC chart reply -> [[epoch ms, close], ...] within the range, thinned to at most `limit` points."""
    pts = [[int(b["tradeTimeinMills"]), round(float(b["close"]), 2)]
           for b in (raw.get("barData") or {}).get("priceBars") or [] if b.get("close")]
    if pts and rng in WINDOW_DAYS:
        start = pts[-1][0] - WINDOW_DAYS[rng] * 86400 * 1000
        pts = [p for p in pts if p[0] >= start]
    step = max(1, -(-len(pts) // limit))
    return pts[::-1][::step][::-1]  # thin from the newest end so the last point survives


def chart(url: str) -> dict:
    """CNBC's chart reply. It sometimes says 200 with status ERROR (its backend's 503), so try three times."""
    for wait in (1, 3, None):
        raw = fetch_json(url)
        if (raw.get("barData") or {}).get("priceBars"):
            return raw
        if wait is None:
            raise ValueError(raw.get("statusMessage") or "no prices in the reply")
        time.sleep(wait)


def markets(cfg: dict) -> dict:
    syms = [cfg["main"], *cfg.get("others", [])]
    qurl = CNBC_QUOTE.format(quote("|".join(s["symbol"] for s in syms), safe=""))
    jobs = {"quote": (fetch_json, qurl)}
    for r in RANGES:
        jobs["chart" + r] = (chart, CNBC_CHART.format(r, quote(cfg["main"]["symbol"], safe="")))
    for s in syms:
        jobs["ytd" + s["symbol"]] = (fetch_json, YAHOO_YTD.format(quote(s["yahoo"], safe="")))
    with ThreadPoolExecutor(6) as ex:
        futs = {k: ex.submit(_try, f"markets {k}", fn, url) for k, (fn, url) in jobs.items()}
        got = {k: f.result() for k, f in futs.items()}
    quotes = {}
    for q in ((got["quote"] or {}).get("FormattedQuoteResult") or {}).get("FormattedQuote") or []:
        quotes[q.get("symbol")] = {k: q.get(k) for k in QUOTE_KEYS}
    ytd = {}
    for s in syms:
        meta = (((got["ytd" + s["symbol"]] or {}).get("chart") or {}).get("result") or [{}])[0].get("meta") or {}
        if meta.get("chartPreviousClose"):
            ytd[s["symbol"]] = meta["chartPreviousClose"]
    # 5D stays fine-grained: on weekends the page draws Friday's session from it.
    charts = {r: bars(got["chart" + r], r, 1500 if r == "5D" else 400) for r in RANGES if got["chart" + r]}
    return {
        "symbols": [{"symbol": s["symbol"], "name": s["name"]} for s in syms],
        "quote_url": qurl,
        "chart_url": CNBC_CHART.format("{range}", quote(cfg["main"]["symbol"], safe="")),
        "quotes": quotes, "ytd_base": ytd, "charts": charts,
    }


# ---------------------------------------------------------------- sports

def _score(c: dict) -> str:
    s = c.get("score")
    if isinstance(s, dict):
        s = s.get("displayValue", s.get("value"))
    if isinstance(s, float) and s.is_integer():
        s = int(s)
    return "" if s is None else str(s)


def _event(ev: dict, team_id: str, college: bool = False) -> dict | None:
    comp = (ev.get("competitions") or [{}])[0]
    cs = comp.get("competitors") or []
    us = next((c for c in cs if str(c.get("id")) == team_id), None)
    them = next((c for c in cs if c is not us), None)
    if not us or not them:
        return None
    st = ((comp.get("status") or ev.get("status") or {}).get("type") or {})
    opp = them.get("team") or {}
    out = {
        "t": _ts(comp.get("date") or ev.get("date")),
        "done": bool(st.get("completed")),
        "home": us.get("homeAway") == "home",
        "opp": (them.get("team") or {}).get("abbreviation") or (them.get("team") or {}).get("shortDisplayName", ""),
        # ESPN's short college names are abbreviated ("Grace Chrstn"), so use the school's.
        "opp_name": (opp.get("location") if college else "") or opp.get("shortDisplayName") or opp.get("displayName", ""),
        "rank": ((us.get("curatedRank") or {}).get("current")),
        "post": (ev.get("seasonType") or {}).get("type") in (3, "3") or (ev.get("season") or {}).get("type") == 3,
        "pre": (ev.get("seasonType") or {}).get("type") in (1, "1"),
    }
    if not out["done"]:
        tv = next((b["media"]["shortName"] for b in comp.get("broadcasts") or [] if (b.get("media") or {}).get("shortName")), "")
        out.update(tv=tv, tbd=comp.get("timeValid") is False or ev.get("timeValid") is False)  # tbd: the day is set, the hour isn't
    else:
        a, b = _score(us), _score(them)
        if us.get("winner"):
            res = "W"
        elif them.get("winner"):
            res = "L"
        else:
            try:
                res = "W" if float(a) > float(b) else "L" if float(a) < float(b) else "T"
            except ValueError:
                res = ""
        detail = st.get("shortDetail") or ""
        out.update(res=res, us=a, them=b, extra="OT" if "OT" in detail else "SO" if "SO" in detail else "")
    return out


def _streak(done: list[dict]) -> int:
    """Games in a row won (4) or lost (-4), oldest game first in `done`; 0 after a tie or with no games."""
    n = 0
    for g in reversed(done):
        step = {"W": 1, "L": -1}.get(g["res"], 0)
        if not step or n * step < 0:
            break
        n += step
    return n


def _standings_index(raw) -> dict:
    """League standings reply -> {team id: {stat name: (value, displayValue)}}."""
    out = {}

    def walk(node):
        if isinstance(node, dict):
            for e in (node.get("standings") or {}).get("entries") or []:
                tid = str((e.get("team") or {}).get("id"))
                out[tid] = {s.get("name"): (s.get("value"), s.get("displayValue")) for s in e.get("stats") or []}
            for ch in node.get("children") or []:
                walk(ch)
    walk(raw or {})
    return out


def _fpi_odds(raw) -> dict:
    """NFL Football Power Index -> {team id: chance of making the playoffs, 0-100}."""
    if not raw:
        return {}
    cats = {c.get("name"): c.get("names") or [] for c in raw.get("categories") or []}
    names = cats.get("projections") or []
    if "probmakeplayoffs" not in names:
        return {}
    i = names.index("probmakeplayoffs")
    out = {}
    for t in raw.get("teams") or []:
        for c in t.get("categories") or []:
            vals = c.get("values") or []
            if c.get("name") == "projections" and len(vals) > i and vals[i] is not None:
                out[str((t.get("team") or {}).get("id"))] = float(vals[i])
    return out


def _team(league: dict, t: dict, now: float) -> dict | None:
    base = f"{ESPN}/site/v2/sports/{league['path']}/teams/{t['espn']}/schedule"
    first = fetch_json(base)
    events = list(first.get("events") or [])
    team = first.get("team") or {}
    # The default reply can be just the postseason, or next season's schedule (MLB in winter),
    # so also ask for the season the record belongs to: regular season and postseason apart.
    year = str(team.get("seasonSummary") or "")[:4]
    season = f"season={year}&" if year.isdigit() else ""
    extra = [f"?{season}seasontype=2", f"?{season}seasontype=3"]
    if league["path"].startswith("soccer"):
        extra = [f"?{season}"] if season else []
    with ThreadPoolExecutor(2) as ex:
        for more in ex.map(lambda q: _try(f"{league['id']} {t['espn']} {q}", fetch_json, base + q), extra):
            events += (more or {}).get("events") or []
    tid = str(team.get("id"))
    seen, games = set(), []
    for ev in events:
        if ev.get("id") in seen:
            continue
        seen.add(ev.get("id"))
        g = _event(ev, tid, "college" in league["path"])
        if g and g["t"]:
            games.append(g)
    games.sort(key=lambda g: g["t"])
    done = [g for g in games if g["done"]]
    upcoming = [g for g in games if not g["done"] and g["t"] > now - 6 * 3600]
    last, nxt = (done[-1] if done else None), (upcoming[0] if upcoming else None)
    window = IN_SEASON_DAYS * 86400
    in_season = bool((last and now - last["t"] < window) or (nxt and nxt["t"] - now < window))
    rank = next((g["rank"] for g in reversed(games) if g["rank"]), None)
    regular = [g for g in done if not g["pre"]]
    color, alt = team.get("color") or "555555", team.get("alternateColor") or ""
    return {
        "league": league["id"], "id": tid, "espn": str(t["espn"]),
        "name": team.get("name") or team.get("displayName", ""), "full": team.get("displayName", ""),
        "abbr": team.get("abbreviation", ""), "color": "#" + color, "alt": "#" + alt if alt else "",
        "site": t.get("site") or team.get("clubhouse", ""), "detail": bool(t.get("detail")),
        "record": team.get("recordSummary", ""), "season": team.get("seasonSummary", ""),
        "standing": re.sub(r" in null$| Division", "", team.get("standingSummary") or ""),
        "rank": rank if rank and rank <= 25 else None,
        "in_season": in_season, "last": last, "next": nxt,
        "after": upcoming[1] if len(upcoming) > 1 else None,  # shown once `next` has started
        "streak": _streak(regular), "form": "".join(g["res"] for g in regular[-5:]),  # e.g. "WWLWW", newest last
    }


def sports(cfg: dict, now: float) -> dict:
    leagues = {lg["id"]: lg for lg in cfg["leagues"]}
    with ThreadPoolExecutor(8) as ex:
        tfuts = [ex.submit(_try, f"team {t['league']} {t['espn']}", _team, leagues[t["league"]], t, now)
                 for t in cfg["teams"]]
        detail_leagues = {t["league"] for t in cfg["teams"] if t.get("detail")}
        sfuts = {lg: ex.submit(_try, f"standings {lg}", fetch_json,
                               f"{ESPN}/v2/sports/{leagues[lg]['path']}/standings?level=3") for lg in detail_leagues}
        fpi = ex.submit(_try, "nfl fpi", fetch_json, f"{ESPN}/fitt/v3/sports/football/nfl/powerindex") \
            if "nfl" in detail_leagues else None
        teams = [f.result() for f in tfuts]
        stand = {lg: _standings_index(f.result()) for lg, f in sfuts.items()}
        odds = {"nfl": _fpi_odds(fpi.result() if fpi else None)}
    out = []
    for t in teams:
        if not t:
            continue
        if t["detail"]:
            st = stand.get(t["league"], {}).get(t["id"], {})
            gb = (st.get("gamesBehind") or (None, None))[0]
            t["gb"] = (st.get("gamesBehind") or (None, ""))[1] if gb and gb > 0 else ""
            clinch = (st.get("clincher") or (None, ""))[1] or ""
            t["clinch"] = "eliminated" if clinch.lower() == "e" else "clinched" if clinch.lower() in ("x", "y", "z", "w", "*") else ""
            p = odds.get(t["league"], {}).get(t["id"])
            if p is None and st.get("playoffPercent") and st["playoffPercent"][0] is not None:
                p = float(st["playoffPercent"][0])
                # Some seasons ESPN sends 0-1, others 0-100: the league's best team tells which.
                top = max((s["playoffPercent"][0] or 0 for s in stand[t["league"]].values() if s.get("playoffPercent")), default=0)
                p = p * 100 if top <= 1 else p
            t["odds"] = round(p, 1) if p is not None else None
        out.append(t)
    return {"leagues": [{"id": lg["id"], "name": lg.get("name", "")} for lg in cfg["leagues"]], "teams": out}


# ---------------------------------------------------------------- all

def build_dashboard(path: Path = ROOT / "dashboard.yaml", now: float | None = None) -> dict:
    now = now or time.time()
    cfg = yaml.safe_load(path.read_text())
    out = {"generated": now}
    for key, fn, args in (("weather", weather, (cfg["weather"],)), ("markets", markets, (cfg["markets"],)),
                          ("sports", sports, (cfg["sports"], now))):
        out[key] = _try(key, fn, *args)
    sp = (out.get("sports") or {}).get("teams") or []
    for t in sp:
        last = t["last"]
        log(f"{t['league']:4s} {t['full']:24s} {t['record']:9s} {t['standing']:22s} "
            f"{'in season' if t['in_season'] else 'off-season':10s} "
            f"last={last and (last['res'] + ' ' + last['us'] + '-' + last['them'] + ' ' + last['opp'])} "
            f"gb={t.get('gb', '')} odds={t.get('odds')} rank={t['rank']}")
    mk = out.get("markets") or {}
    log(f"markets: quotes={list(mk.get('quotes', {}))} ytd={mk.get('ytd_base')} "
        f"charts={ {r: len(v) for r, v in mk.get('charts', {}).items()} }")
    w = (out.get("weather") or {}).get("data") or {}
    log(f"weather: now {(w.get('current') or {}).get('temperature_2m')}F, "
        f"{len((w.get('daily') or {}).get('time') or [])} days")
    return out


if __name__ == "__main__":
    d = build_dashboard()
    print("DASHJSON " + json.dumps(d, separators=(",", ":")))
