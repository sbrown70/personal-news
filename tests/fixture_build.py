#!/usr/bin/env python3
"""Offline smoke test: run the full build against made-up feeds and check the result.

    python3 tests/fixture_build.py [out_dir]

No network needed. Feeds not listed below simply "fail" (expected). Without
network the similarity model can't download, so merging falls back to TF-IDF
and a few merges look odd; that's expected here, not a bug. Exits with an error
if a story that should show doesn't, or the other way round (see the end).
"""
import email.utils
import json
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build  # noqa: E402
import os  # noqa: E402
os.environ.setdefault("NEWS_TFIDF_ONLY", "1")  # the model can't download offline; skip the retries

now = time.time()
def rss(items):
    body = "".join(f"<item><title>{t}</title><link>{l}</link><description>{d}</description><author>{a}</author><pubDate>{email.utils.formatdate(now-h*3600)}</pubDate></item>" for t,l,d,a,h in items)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>x</title>{body}</channel></rss>".encode()
FEEDS = {
 "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml": rss([
   ("Army Rejected a Cleaner Option to Destroy Explosives in Iowa","https://www.nytimes.com/2026/11/21/us/army-iowa.html","Records reviewed by The Times show the Army chose open burning.","x",3),
   ("Fed Holds Interest Rates Steady, Signals Cuts Later This Year","https://www.nytimes.com/2026/11/21/business/fed-rates.html","The Federal Reserve kept interest rates unchanged and signaled cuts.","x",2),
 ] + [(f"Filler front story number {k} about city budget votes","https://www.nytimes.com/2026/11/21/nyregion/f%d.html"%k,"Council voted.","x",4) for k in range(5)] + [
   ("Why Nostalgia for Tamagotchis, the Virtual Pets, Won't Die","https://www.nytimes.com/2026/11/21/style/tamagotchi.html","Millennials are answering the beeping call.","x",1),
 ]),
 "https://api.axios.com/feed/": rss([
   ("Fed holds interest rates steady, signals cuts later this year","https://www.axios.com/2026/11/21/fed-rates","The Federal Reserve kept interest rates unchanged and signaled cuts.","x",1.8),
   ("Exclusive: Startup raises $40 million for robot lawn mowers","https://www.axios.com/2026/11/21/mowers","A robotics startup raised money.","x",2),
 ]),
 "https://www.semafor.com/rss.xml": rss([
   ("Tigers sign ace Tarik Skubal to record contract extension","https://www.semafor.com/article/11/21/2026/skubal","Detroit and ace Tarik Skubal agreed to a record contract extension.","x",7.5),
 ]),
 "https://feeds.washingtonpost.com/rss/business": rss([
   ("Federal Reserve leaves interest rates unchanged, signals cuts ahead","https://www.washingtonpost.com/business/2026/11/21/fed-rates/","The Fed held interest rates steady and signaled cuts later this year.","x",1.5),
   ("Man convicted of starting deadly Palisades fire in California","https://www.washingtonpost.com/the-seven/2026/11/21/palisades-fire/","A jury convicted him.","x",3),
   ("A stray puppy hopped onto a car salesman's lap and saved her life","https://www.washingtonpost.com/lifestyle/2026/11/21/puppy/","Heartwarming.","x",4),
 ]),
 "https://www.mlb.com/feeds/news/rss.xml": rss([
   ("Might LA deal Teo to give De Paula a longer look in '27?","https://www.mlb.com/news/teo","x","Sonja Chen",3),
   ("What the Padres' improved infield defense might mean for their offseason","https://www.mlb.com/news/padres","x","Jared Greenspan",6),
   ("Hot Stove Rumors: Webb, Peralta, Mets, Yankees","https://www.mlb.com/news/rumors","x","MLB.com",2),
   ("2 free-agent outfielders, nearly identical stats. Who is the better investment?","https://www.mlb.com/news/petriello","x","Mike Petriello",5),
   ("Tigers sign Tarik Skubal to record extension","https://www.mlb.com/news/skubal","Detroit and ace Tarik Skubal agreed to a record contract extension.","",8),
 ]),
 "https://www.nytimes.com/athletic/rss/mlb/": rss([
   ("Tarik Skubal, Tigers agree to record extension: Sources","https://www.nytimes.com/athletic/1/skubal/","Ace Tarik Skubal and the Detroit Tigers agreed to a record contract extension.","",7),
   ("Why the Giants are listening to trade offers for ace Logan Webb","https://www.nytimes.com/athletic/2/webb/","x","",2),
   ("Inside the Skubal deal: how the Tigers kept their ace","https://www.nytimes.com/athletic/3/inside/","Long read.","",5),
   ("The best and worst uniforms of the season ranked","https://www.nytimes.com/athletic/4/unis/","Fun list.","",5),
 ]),
 "https://gmauthority.com/blog/feed/": rss([
   ("1962 Chevy Corvette vs. 1967 Chevy Corvette Convertible: Which One Would You Buy?","https://gmauthority.com/blog/a/","x","",10),
   ("Buick Envista Discount, Lease, Finance Deals For November 2026","https://gmauthority.com/blog/b/","x","",11),
   ("GM Adds New Chevrolet Pickup Experience Drive Events In Argentina","https://gmauthority.com/blog/c/","x","",12),
   ("GM Stock Value Plummets 8 Percent During Week Of November 16th","https://gmauthority.com/blog/d/","x","",9),
   ("Odd headline with &amp;lt;!--&amp;lt;script&amp;gt; in it: GM recalls trucks","https://gmauthority.com/blog/f/","x","",9),
   ("Chevy Trax Gets New Seat Fabric Option For 2027 Model Year","https://gmauthority.com/blog/e/","x","",9),
 ]),
}
# The Water cooler tab's local feeds.
WDIV = "https://www.clickondetroit.com/arc/outboundfeeds/rss/category/%s/?outputType=xml"
FEEDS |= {
 WDIV % "news/local": rss([
   ("Road commission approves new roundabout plan for Telegraph Road","https://www.clickondetroit.com/1","The road commission approved a roundabout plan for Telegraph Road.","",3),
   ("Man arrested after downtown robbery at gas station","https://www.clickondetroit.com/2","Police arrested him.","",2),
   ("Novi library adds a sledding hill beside the new wing","https://www.clickondetroit.com/3","Bring a sled.","",5),
 ]),
 "https://www.wxyz.com/news/local-news.rss": rss([
   ("Road commission approves roundabout plan for Telegraph Road","https://www.wxyz.com/1","The road commission approved a roundabout plan for Telegraph Road.","",4),
   ("Where to party on New Year's Eve in metro Detroit","https://www.wxyz.com/2","A list.","",4),
   ("Michigan State Police trooper honored for rescue on ice","https://www.wxyz.com/3","A rescue.","",4),
 ]),
 "https://news.google.com/rss/headlines/section/topic/SPORTS?hl=en-US&gl=US&ceid=US:en": rss([
   ("Rose Bowl postponed to Saturday because of heavy rain - ESPN","https://news.google.com/s1","","",3),
   ("Lions clinch the NFC North title with a win over the Bears - ESPN","https://news.google.com/s2","","",3),
 ]),
 "https://www.cbssports.com/rss/headlines/": rss([
   ("Rose Bowl postponed to Saturday after heavy rain","https://www.cbssports.com/1","","",3),
   ("Best promo code for the Rose Bowl postponed to Saturday","https://www.cbssports.com/2","","",3),
   ("Which goalie prospect has the brightest future","https://www.cbssports.com/3","","",3),
 ]),
 WDIV % "sports": rss([
   ("Lions left tackle returns to practice ahead of Monday night","https://www.clickondetroit.com/4","He practiced in full.","",6),
   ("Michigan football introduces its new head coach in Ann Arbor","https://www.clickondetroit.com/5","He met the press.","",30),
   ("Villanova player signs with overseas club after long wait","https://www.clickondetroit.com/6","Overseas.","",6),
 ]),
}
class R:
    def __init__(s, c, code=200): s.content=c; s.status_code=code; s.text=c.decode() if c else ""
    def raise_for_status(s):
        if s.status_code!=200: raise Exception(f"HTTP {s.status_code}")
build.http_get = lambda url, timeout=25: R(FEEDS[url]) if url in FEEDS else R(b"", 404)
# The Dashboard's sports, weather and markets: a saved real reply (refresh it with the
# debug workflow's "dashboard" switch: the DASHJSON line in its log).
import dashboard  # noqa: E402
dashboard.build_dashboard = lambda *a, **k: json.loads((ROOT / "tests" / "dash_sample.json").read_text())
import watercooler  # noqa: E402
sample = json.loads((ROOT / "tests" / "cooler_sample.json").read_text())  # from the debug workflow's "cooler" switch
for part in ("teams", "trends", "alerts", "playoffs"):
    setattr(watercooler, part, lambda *a, _p=part: sample[_p])
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
build.build(ROOT / "sources.yaml", out, None)
html = (out / "index.html").read_text()
d = json.loads(re.search(r"const DATA = (.*?);\n", html).group(1))
print("\nSHOWN:"); [print(f"  {c['signal'] or '':15s} {[l['outlet'] for l in c['links']]} {c['title'][:70]}") for c in d["clusters"]]
print("HELD:"); [print(f"  {c['reason']:32s} [{c['links'][0]['outlet']}] {c['title'][:70]}") for c in d["held"]]

shown = {c["title"]: c for c in d["clusters"]}
everything = json.dumps(d["clusters"] + d["held"])
bad = []
def check(ok, what):
    if not ok:
        bad.append(what)
def is_shown(words): return any(words in t for t in shown)
def is_held(words): return any(words in c["title"] for c in d["held"])
fed = next((c for c in d["clusters"] if "Fed" in c["title"]), None)
check(fed and [l["outlet"] for l in fed["links"]] == ["Axios", "NYT", "WaPo"], "the Fed card should link Axios, NYT, WaPo in that order")
check(fed and fed["title"].startswith("Fed Holds Interest Rates Steady, Signals"), "the Fed card should carry NYT's headline, not Axios's")
check(fed and fed["url"].startswith("https://www.nytimes.com/"), "the Fed headline should open NYT's story")
check(fed and fed["outlets"] == 2, "Axios shouldn't count as an outlet")
check("lawn mowers" not in everything, "a story only Axios has should be skipped")
check("semafor.com" not in everything, "Semafor shouldn't join a card without NYT or WaPo")
for w in ("Army Rejected", "Man convicted", "nearly identical stats", "Inside the Skubal deal", "GM Stock Value"):
    check(is_shown(w), f"should be shown: {w}")
for w in ("Tamagotchis", "stray puppy", "Might LA deal", "Hot Stove Rumors", "infield defense", "Which One Would You Buy", "Buick Envista Discount"):
    check(is_held(w), f"should be held back: {w}")
cool = d["cooler"]
heads = lambda cards: [c["title"] for c in cards]  # noqa: E731
team = lambda name: next(t for t in cool["teams"] if t["full"] == name)  # noqa: E731
check(len(cool["local"]["talked"]) == 1 and len(cool["local"]["talked"][0]["links"]) == 2, "the roundabout should be one local story with two links")
check(heads(cool["local"]["nearby"]) == ["Novi library adds a sledding hill beside the new wing"], "a one-outlet story should need a nearby town")
check(heads(cool["local"]["to_do"]) == ["Where to party on New Year's Eve in metro Detroit"], "New Year's Eve should be under things to do")
check(heads(team("Detroit Lions")["news"]) == ["Lions left tackle returns to practice ahead of Monday night"], "the Lions headline should be with the Lions")
check(any("Skubal" in t for t in heads(team("Detroit Tigers")["news"])), "the page's Tigers stories should be with the Tigers")
check(heads(cool["campus"]) == ["Michigan football introduces its new head coach in Ann Arbor"], "college headlines should be teams, not the State Police")
check("robbery" not in json.dumps(cool), "one-outlet routine crime should be left out")
check([c["title"] for c in cool["big"]["news"]] == ["Rose Bowl postponed to Saturday after heavy rain"] and len(cool["big"]["news"][0]["links"]) == 2, "the postponed Rose Bowl should be one national sports story with two links")
check("goalie prospect" not in json.dumps(cool) and "promo code" not in json.dumps(cool), "sports features and ads should be left out")
check(cool["big"]["events"] and cool["big"]["playoffs"], "the sports calendar and playoffs should be there")
check("roundabout" not in everything, "water cooler stories shouldn't join the rest of the page")
page_json = html[html.index("const DATA = "):html.index(";\n", html.index("const DATA = "))]
check("<" not in page_json, "no raw < may reach the page's data (a headline could break the page)")
json.loads((out / "version.json").read_text())
if bad:
    sys.exit("\nFAILED:\n  " + "\n  ".join(bad))
print("\nAll checks passed.")
