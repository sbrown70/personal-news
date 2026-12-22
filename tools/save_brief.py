#!/usr/bin/env python3
"""Check brief/draft.json and save it to the reader's private repo, where the page picks it up.

    python3 tools/save_brief.py            # check and save
    python3 tools/save_brief.py --check    # check only

brief/draft.json (format in BRIEFING.md):
  {"top": "...", "items": [...], "following": {"<fid>": {...}}, "also": [...], "watch": [...],
   "proposals": [...], "applied": ["<proposal id>"]}
brief/notes.md, if present, is saved as notes/<date>.md. Reports PROBLEMS and saves nothing if a line
has no source, an id is wrong, or something is too long to read over coffee.
"""
import json
import os
import re
import sys
import time

import state_repo as sr

KEEP_EVENTS, KEEP_NOTES_DAYS = 60, 45


def main() -> None:
    draft = json.loads((sr.ROOT / "brief" / "draft.json").read_text())
    inp = json.loads((sr.ROOT / "brief" / "input.json").read_text())
    sr.pull()
    state = sr.load("state.json", {})
    follows = state.get("follows", {})
    story_ids = {s["id"] for s in inp["stories"]} | {s["id"] for f in inp["following"] for s in f["page_stories"]}
    now, today = time.time(), time.strftime("%Y-%m-%d")
    bad = []

    def need(ok, what):
        if not ok:
            bad.append(what)

    def text(v, where, most):
        need(isinstance(v, str) and v.strip(), f"{where}: empty")
        need(len(str(v)) <= most, f"{where}: {len(str(v))} characters; keep it under {most}")
        need(not re.search(r"\*\*|https?://|^#", str(v)), f"{where}: plain sentences only, no markdown or links")
        return str(v).strip()

    def sources(e, where):
        src = e.get("src") or []
        need(src, f"{where}: no source. Every line needs at least one link")
        for x in src:
            need(isinstance(x, dict) and x.get("outlet") and re.match(r"https?://", str(x.get("url", ""))), f"{where}: a source needs outlet and url")
        return [{"outlet": x.get("outlet"), "url": x.get("url")} for x in src if isinstance(x, dict)][:5]

    def ids(e, where):
        for i in e.get("ids") or []:
            need(i in story_ids, f"{where}: {i!r} isn't a story id in brief/input.json")
        return e.get("ids") or []

    unknown = set(draft) - {"top", "items", "following", "also", "watch", "proposals", "applied"}
    need(not unknown, f"unknown keys: {sorted(unknown)}")
    need(3 <= len(draft.get("items") or []) <= 8, "items: write 3 to 8")
    need(len(draft.get("also") or []) <= 8, "also: 8 at most")
    need(len(draft.get("watch") or []) <= 4, "watch: 4 at most")
    brief = {"v": 1, "date": today, "at": now, "top": text(draft.get("top"), "top", 400), "items": [], "following": [], "also": [], "watch": []}
    sid = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
    if sid:
        brief["session"] = "https://claude.ai/code/session_" + sid.split("_", 1)[-1]
    for n, e in enumerate(draft.get("items") or []):
        w = f"items[{n}]"
        need(e.get("basis") in ("read", "summary"), f'{w}: basis must be "read" (you read an article in full) or "summary"')
        brief["items"].append({"head": text(e.get("head"), w + ".head", 90), "text": text(e.get("text"), w + ".text", 900),
                               "ids": ids(e, w), "src": sources(e, w), "basis": e.get("basis"), "line": e.get("line", "")})
    for key, most in (("also", 260), ("watch", 260)):
        for n, e in enumerate(draft.get(key) or []):
            brief[key].append({"text": text(e.get("text"), f"{key}[{n}]", most), "ids": ids(e, f"{key}[{n}]"), "src": sources(e, f"{key}[{n}]")})

    threads = sr.load("following.json", {}).get("threads", {})
    for fid, t in (draft.get("following") or {}).items():
        w = f"following[{fid}]"
        need(fid in follows, f"{w}: the reader isn't following that")
        th = threads.setdefault(fid, {"events": []})
        th["name"] = follows.get(fid, {}).get("name", fid)
        th["stands"] = text(t.get("stands"), w + ".stands", 700)
        th["next"] = text(t["next"], w + ".next", 260) if t.get("next") else ""
        have = {(e["date"], e["text"]) for e in th["events"]}
        for n, e in enumerate(t.get("events") or []):
            we = f"{w}.events[{n}]"
            need(re.fullmatch(r"20\d\d-\d\d-\d\d", str(e.get("date"))) and str(e.get("date")) <= today, f"{we}: date must be YYYY-MM-DD, not in the future")
            ev = {"date": e.get("date"), "text": text(e.get("text"), we, 320), "src": sources(e, we), "at": now}
            if (ev["date"], ev["text"]) not in have:
                th["events"].append(ev)
        th["events"] = sorted(th["events"], key=lambda e: (e["date"], e["at"]))[-KEEP_EVENTS:]
        th["ids"] = sorted(set(ids(t, w)) | set(th.get("ids", [])[-40:]))
        th["at"] = now
        if t.get("update"):
            brief["following"].append({"fid": fid, "name": th["name"], "text": text(t["update"], w + ".update", 420), "src": sources(t, w)})
    # A story they stopped following keeps its timeline for two months, in case they pick it up again.
    threads = {f: t for f, t in threads.items() if f in follows or now - t.get("at", 0) < 60 * 86400}

    props = sr.load("proposals.json", {}).get("items", [])
    for p in props:
        if p["id"] in (draft.get("applied") or []):
            p["done"] = True
    for n, p in enumerate(draft.get("proposals") or []):
        w = f"proposals[{n}]"
        pid = sr.slug(p.get("text", "")) + "-" + today
        props = [x for x in props if x["id"] != pid]  # saving again replaces it
        props.append({"id": pid, "at": now, "text": text(p.get("text"), w + ".text", 200),
                      "why": text(p.get("why"), w + ".why", 260), "theme": text(p.get("theme"), w + ".theme", 300)})
    need(len(draft.get("proposals") or []) <= 3, "proposals: 3 at most")

    if bad:
        print("PROBLEMS, nothing saved (fix brief/draft.json and run again):\n  " + "\n  ".join(bad))
        sys.exit(1)
    size = sum(len(e.get("head", "") + e["text"]) for k in ("items", "following", "also", "watch") for e in brief[k])
    print(f"OK: {len(brief['items'])} stories ({sum(e['basis'] == 'read' for e in brief['items'])} read in full), "
          f"{len(brief['following'])} followed-story updates, about {max(1, round(size / 5.8 / 160))} min to hear.")
    if "--check" in sys.argv:
        return
    sr.dump("brief.json", brief)
    sr.dump("following.json", {"v": 1, "at": now, "threads": threads})
    if props:
        sr.dump("proposals.json", {"v": 1, "items": [p for p in props if now - p["at"] < 120 * 86400]})
    notes = sr.ROOT / "brief" / "notes.md"
    if notes.exists() and now - notes.stat().st_mtime < 20 * 3600:
        (sr.STATE / "notes").mkdir(exist_ok=True)
        (sr.STATE / "notes" / f"{today}.md").write_text(notes.read_text())
    else:
        print("Note: no fresh brief/notes.md, so no reading notes were saved.")
    for old in (sr.STATE / "notes").glob("20*.md"):
        if old.stem < time.strftime("%Y-%m-%d", time.localtime(now - KEEP_NOTES_DAYS * 86400)):
            old.unlink()
    sr.push(f"Morning brief {today}")
    print("Saved. The page shows it the next time it's opened.")


if __name__ == "__main__":
    main()
