#!/usr/bin/env python3
"""Debug helper: show what a URL returns. Feeds: list entries. robots.txt: the rules for Claude. HTML: feed links and article links."""
import json
import re
import sys

import feedparser
import requests

UA = "Mozilla/5.0 (compatible; personal-news-aggregator/1.0)"
# Sent so the log shows whether a browser on the published page could fetch the URL (CORS).
ORIGIN = "https://sbrown70.github.io"


def skeleton(v, depth=0, out=None):
    """Compact outline of a JSON value: keys, list lengths, sample leaves."""
    out = [] if out is None else out
    pad = "      " + "  " * depth
    if len(out) > 160 or depth > 7:
        return out
    if isinstance(v, dict):
        for k, x in list(v.items())[:40]:
            if isinstance(x, (dict, list)):
                out.append(f"{pad}{k}: {'{...}' if isinstance(x, dict) else f'[{len(x)}]'}")
                skeleton(x, depth + 1, out)
            else:
                out.append(f"{pad}{k}: {json.dumps(x)[:70]}")
    elif isinstance(v, list) and v:
        if not isinstance(v[0], (dict, list)):
            out.append(f"{pad}= {json.dumps(v[:24])[:400]}")
            return out
        names = [x.get("name") for x in v if isinstance(x, dict) and x.get("name")]
        if len(names) > 1:
            out.append(f"{pad}(names: {', '.join(map(str, names))[:1500]})")
        skeleton(v[0], depth, out)
    return out
for url in sys.argv[1:]:
    # url#a.0.b shows only that part of a JSON reply (dict keys and list indexes, dot-separated).
    url, _, path = url.partition("#")
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Origin": ORIGIN}, timeout=25)
    except Exception as ex:
        print(f"=== {url} -> ERROR {ex}")
        continue
    body, ctype = r.text, r.headers.get("content-type") or ""
    print(f"=== {url} -> {r.status_code} {ctype} final={r.url} len={len(body)}")
    hops = " ".join(f"{h.status_code}:{h.url}" for h in r.history)
    print(f"    took {r.elapsed.total_seconds():.1f}s to headers" + (f"; redirects {hops}" if hops else ""))
    print(f"    cors: access-control-allow-origin={r.headers.get('access-control-allow-origin')!r}")
    if r.url.endswith("/robots.txt"):  # may Claude read this site? (used to pick BRIEFING.md's outlets)
        rules, agents, fresh = {}, [], True
        for line in body.splitlines():
            key, _, val = line.split("#")[0].partition(":")
            key, val = key.strip().lower(), val.strip()
            if key == "user-agent":
                agents = ([] if fresh else agents) + [val.lower()]
                fresh = False
            elif key in ("allow", "disallow"):
                fresh = True
                for a in agents:
                    rules.setdefault(a, []).append(f"{key} {val or '(nothing)'}")
        for a in ("claude-user", "claudebot", "claude-searchbot", "claude-web", "anthropic-ai", "*"):
            if a in rules:
                print(f"    {a}: {len(rules[a])} rules: {'; '.join(rules[a][:8])[:300]}")
        continue
    if "json" in ctype or body.lstrip()[:1] in "{[":
        try:
            data = r.json()
            if isinstance(data, dict):
                print("    top-level keys:", list(data)[:30])
            for part in filter(None, path.split(".")):
                data = data[int(part)] if isinstance(data, list) else data[part]
            print("\n".join(skeleton(data)))
            continue
        except (ValueError, KeyError, IndexError, TypeError) as ex:
            print("    json error:", repr(ex)[:200])
    feed = feedparser.parse(r.content)
    if feed.entries:
        print(f"    FEED '{feed.feed.get('title')}' with {len(feed.entries)} entries")
        for n, e in enumerate(feed.entries[:30]):
            tags = [t.get("term") for t in e.get("tags", [])][:5]
            print(f"    - #{n} {e.get('published','')[:22]} | {e.get('title','')[:75]} | author={e.get('author','')} | tags={tags} | {e.get('link','')[:90]}")
        continue
    print("    start:", re.sub(r"\s+", " ", body[:200]))
    authors = re.findall(r'"author"\s*:\s*\[?\s*\{[^}]*?"name"\s*:\s*"([^"]+)"', body)
    authors += re.findall(r'<meta[^>]+name=["\']author["\'][^>]+content=["\']([^"\']+)', body, re.I)
    if authors:
        print("    authors:", list(dict.fromkeys(authors))[:6])
    feeds = sorted(set(re.findall(r'href=["\']([^"\']*(?:rss|feed|atom|\.xml)[^"\']*)', body, re.I)))[:10]
    if feeds:
        print("    feed-ish links:", feeds)
    arts = list(dict.fromkeys(re.findall(r'href=["\']((?:https?://[^"\']+)?/20\d\d/\d\d/\d\d/[^"\'#?]+)', body)))
    print(f"    {len(arts)} dated article links:", arts[:25])
    other = list(dict.fromkeys(re.findall(r'href=["\'](/(?:research|paper|papers|article|articles|post|posts)/[^"\'#?]+)', body)))
    if other:
        print(f"    {len(other)} other content links:", other[:15])
