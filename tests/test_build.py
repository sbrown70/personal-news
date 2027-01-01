#!/usr/bin/env python3
"""Checks for the parts of the build that protect the page: python3 tests/test_build.py (no network)."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build  # noqa: E402

build.RETRY_WAIT = 0
now = time.time()


class R:
    def __init__(self, code, data=None):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def lost(fn):
    try:
        fn()
    except build.LostHistory:
        return True
    return False


# Losing the last build's stories: retry, then stop rather than publish an empty page.
good = {"items": [{"id": "a", "title": "t", "url": "https://x", "time": now}, {"id": "b", "title": "no time", "url": "https://x", "time": None}]}
replies = [R(404), R(503), R(200, good)]
build.http_get = lambda *a, **k: replies.pop(0)
assert [i["id"] for i in build.load_previous("https://x/items.json")["items"]] == ["a"]
build.http_get = lambda *a, **k: R(404)
assert lost(lambda: build.load_previous("https://x/items.json"))
assert build.load_previous(None)["items"] == []

# Headlines with markup inside a word, tracking parameters, storyline and score plumbing.
assert build.strip_html("<b>U.S.</b>’s plan<br>Next") == "U.S.’s plan Next"
assert build.normalize_url("https://x.com/a?refid=7&ref=rss&utm_source=q") == "https://x.com/a?refid=7"

# A price chart that fails keeps the last build's.
dash = {"markets": {"charts": {"1M": [[1, 2.0]], "1Y": []}}}
assert build.keep_charts(dash, {"1Y": [[0, 1.0]], "1M": [[0, 9.0]]}) == {"1Y": [[0, 1.0]], "1M": [[1, 2.0]]}
assert dash["markets"]["charts"]["1Y"] == [[0, 1.0]] and build.keep_charts(None, {"1D": [[0, 1.0]]}) == {"1D": [[0, 1.0]]}

# A quiet or failing source says so.
src = {"name": "x"}
old_post = {"ok": True, "entries": [{"published": now - 47 * 86400}], "backup": False}
assert "47 days old" in build.source_health(src, old_post, 0, 0, {}, now, 72 * 3600)["note"]
down = {"ok": False, "entries": []}
assert "3 builds in a row" in build.source_health(src, down, 0, 0, {"fails": 2, "last_ok": now - 9000}, now, 72 * 3600)["note"]

# The review tool: refuses a shown story without a score, then records everything.
tmp = Path(tempfile.mkdtemp())
(tmp / "review").mkdir()
(tmp / "tools").mkdir()
(tmp / "tools" / "apply_review.py").write_text((ROOT / "tools" / "apply_review.py").read_text())
card = lambda i: {"ids": [i], "title": f"Story {i}"}  # noqa: E731
(tmp / "review" / "pending.json").write_text(json.dumps({"held": [card("h1"), card("h2")], "shown": [card("s1"), card("s2")], "chosen": [card("c1"), card("c2") | {"needs_score": True}], "pairs": []}))
new = {"promote": [{"id": "h1", "why": "x"}], "demote": [{"id": "s2", "why": "y"}], "scores": {"h1": 3},
       "lines": {"s1": "mlb-lockout"}, "storylines": {"mlb-lockout": {"name": "MLB lockout", "about": "Owners and players."}}}
run = lambda: subprocess.run([sys.executable, str(tmp / "tools" / "apply_review.py")], capture_output=True, text=True)  # noqa: E731
(tmp / "review" / "new.json").write_text(json.dumps(new))
out = run()
assert out.returncode == 1 and "missing for s1" in out.stdout and "missing for c2" in out.stdout and "c1" not in out.stdout and "s2" not in out.stdout, out.stdout
new["scores"] |= {"s1": 4, "c2": 2}
(tmp / "review" / "new.json").write_text(json.dumps(new))
out = run()
assert out.returncode == 0, out.stdout + out.stderr
dec = json.loads((tmp / "review" / "decisions.json").read_text())
assert dec["reviewed"]["h1"]["as"] == "shown" and dec["reviewed"]["s2"]["as"] == "held" and dec["reviewed"]["h2"]["as"] == "held"
assert dec["scores"]["s1"]["score"] == 4 and dec["lines"]["s1"]["line"] == "mlb-lockout"

# Scores and storylines reach the cards.
review = {k: {} for k in ("promote", "demote", "keep", "hide", "pairs", "reviewed")} | {"scores": dec["scores"], "lines": dec["lines"]}
cards, _ = build.apply_review([{"id": "s1", "title": "t", "links": [{"id": "s1"}]}], [], review)
assert cards[0]["score"] == 4 and cards[0]["line"] == "mlb-lockout"
assert build.storyline_names(cards, tmp / "review" / "storylines.json") == {"mlb-lockout": "MLB lockout"}

# Water cooler: records mean different things in different sports; streaks; Google Trends' feed.
import dashboard  # noqa: E402
import watercooler as wc  # noqa: E402
hockey, soccer = {"path": "hockey/nhl", "good": .59, "bad": .5}, {"path": "soccer/usa.usl.1", "good": .55, "bad": .42}
assert wc.won_share(hockey, "14-18-5") == (16.5 / 37, 37) and wc.won_share(soccer, "10-10-5") == (15 / 25, 25)
assert wc.won_share({"path": "hockey/pwhl"}, "2-0-1-0") == (2.5 / 3, 3) and wc.won_share(hockey, "") == (None, 0)
assert wc.rating(hockey, "14-18-5")[0] == "bad" and wc.rating(hockey, "3-0-0")[0] == "early"
games = lambda s: [{"res": r} for r in s]  # noqa: E731
assert [dashboard._streak(games(s)) for s in ("LWWW", "WLL", "WWT", "")] == [3, -2, 0, 0]
feed = b"""<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>big thing</title><ht:approx_traffic>1000+</ht:approx_traffic>
<ht:news_item><ht:news_item_title>Why</ht:news_item_title><ht:news_item_url>https://x.com/1</ht:news_item_url><ht:news_item_source>X</ht:news_item_source></ht:news_item></item>
<item><title>no story</title></item></channel></rss>"""
assert wc.trend_items(feed, "U.S.") == [{"q": "big thing", "n": 1000, "place": "U.S.", "why": "Why", "url": "https://x.com/1", "outlet": "X"}]
# A nearby story covered by two outlets isn't lost when bigger stories fill the main list.
import yaml  # noqa: E402
cfg = yaml.safe_load((ROOT / "watercooler.yaml").read_text())
story = lambda t, o, n: {"title": t, "summary": "", "url": f"https://x.com/{o}{n}", "outlet": o, "time": now - n, "tags": []}  # noqa: E731
size = cfg["local"]["talked_about"]
rows = [[story(f"Statewide story {n}", o, n) for o in "ABC"] for n in range(size)] + [[story("Novi votes on a new park", o, 99) for o in "AB"]]
flat, at = [i for r in rows for i in r], 0
groups = []
for r in rows:
    groups.append(list(range(at, at + len(r))))
    at += len(r)
cool = {"at": now, "teams": [], "_cfg": cfg, "_items": flat}
wc.local_topics(cool, lambda items: groups)
assert len(cool["local"]["talked"]) == size and [c["title"] for c in cool["local"]["nearby"]] == ["Novi votes on a new park"]
# Big in sports: playoff games only, whatever else is on ESPN's scoreboard; the calendar drops what's over.
cfp = next(lg for lg in cfg["big_sports"]["playoffs"] if lg["name"] == "College Football Playoff")
side = lambda where, name, score, won: {"homeAway": where, "team": {"location": name}, "score": score, "winner": won, "curatedRank": {"current": 3}}  # noqa: E731
event = lambda label, state="post": {"id": "1", "date": "2027-01-01T17:00Z", "season": {"type": 3}, "status": {"type": {"state": state}}, "links": [],  # noqa: E731
    "competitions": [{"notes": [{"headline": label}], "broadcast": "TNT", "competitors": [side("home", "Notre Dame", "34", True), side("away", "TBD", "0", False)]}]}
g = wc.playoff_game(cfp, event("College Football Playoff Quarterfinal at the Cotton Bowl Presented by X"))
assert g["round"] == "Quarterfinal at the Cotton Bowl" and g["home"] == {"name": "Notre Dame", "seed": 3, "score": "34", "won": True} and g["away"]["name"] == ""
assert wc.playoff_game(cfp, event("Citrus Bowl")) is None and wc.playoff_game(cfp, event("College Football Playoff", "pre"))["home"]["score"] is None
days = {"show": 1, "events": [{"name": "b", "start": "2027-01-09"}, {"name": "a", "start": "2026-12-30", "end": "2027-01-02"}, {"name": "over", "start": "2026-12-31"}]}
assert [e["name"] for e in wc.coming_up(days, 1798830000)] == ["a", "b"]  # Jan 1, 2027
assert all(str(e["start"]) <= str(e.get("end", e["start"])) for e in cfg["big_sports"]["events"])
print("All build checks passed.")
