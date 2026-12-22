#!/usr/bin/env python3
"""Merge the reviewer's verdicts (review/new.json) into review/decisions.json.

new.json format (every list optional, except that every story in `shown`, or marked needs_score, needs a score):
  {
    "scores":    {"<id>": 3},              # 1-4, see REVIEW.md. Required for `shown`, `needs_score` and promoted stories
    "promote":   [{"id": "<any id of a held story>", "why": "short reason"}],
    "demote":    [{"id": "<any id of a shown story>", "why": "short reason"}],
    "same":      [["<id a>", "<id b>"]],   # pairs that ARE the same story
    "different": [["<id a>", "<id b>"]],   # pairs that are NOT
    "lines":     {"<id>": "mlb-lockout"},  # the running story a story belongs to
    "storylines": {"mlb-lockout": {"name": "MLB lockout", "about": "one plain sentence"}}   # new ones only
  }

Every story and pair in review/pending.json is marked reviewed, so it isn't
sent again; pairs you didn't list keep their current merge state. Verdicts
older than 14 days are pruned, and storylines nothing joined for 60 days.
"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP_DAYS = 14
KEEP_LINE_DAYS = 60


def load(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def main() -> None:
    pending = json.loads((ROOT / "review" / "pending.json").read_text())
    new = load(ROOT / "review" / "new.json", {})
    dec_path, line_path = ROOT / "review" / "decisions.json", ROOT / "review" / "storylines.json"
    dec, known = load(dec_path, {}), load(line_path, {})
    for k in ("reviewed", "promote", "demote", "pairs", "scores", "lines"):
        dec.setdefault(k, {})
    now = time.time()

    groups = {k: pending.get(k, []) for k in ("held", "shown", "chosen")}
    ids_in = {k: {i for c in v for i in c["ids"]} for k, v in groups.items()}
    every = set().union(*ids_in.values())
    pair_keys = {"|".join(sorted((p["a"], p["b"]))): p for p in pending["pairs"]}
    problems = []

    unknown = set(new) - {"scores", "promote", "demote", "same", "different", "lines", "storylines"}
    if unknown:
        problems.append(f"unknown keys: {sorted(unknown)}")

    moved = {}  # id -> where it now lives
    for kind, where, to in (("promote", "held", "shown"), ("demote", "shown", "held")):
        for entry in new.get(kind, []):
            if entry.get("id") not in ids_in[where]:
                problems.append(f"{kind}: id {entry.get('id')!r} is not a {where} story")
                continue
            dec[kind][entry["id"]] = {"why": str(entry.get("why", ""))[:120], "at": now}
            card = next(c for c in groups[where] if entry["id"] in c["ids"])
            moved |= {i: to for i in card["ids"]}

    scores = new.get("scores", {})
    for i, n in scores.items():
        if i not in every:
            problems.append(f"scores: id {i!r} is not in pending.json")
        elif n not in (1, 2, 3, 4) or isinstance(n, bool):
            problems.append(f"scores: {i} has {n!r}; use 1, 2, 3 or 4")
        else:
            dec["scores"][i] = {"score": n, "at": now}
    for c in groups["held"] + groups["shown"] + groups["chosen"]:
        shown = (c in groups["shown"] and not any(moved.get(i) == "held" for i in c["ids"])) \
            or any(moved.get(i) == "shown" for i in c["ids"])
        if (shown or c.get("needs_score")) and not any(i in scores for i in c["ids"]):
            problems.append(f"scores: missing for {c['ids'][0]} ({c['title'][:60]})")

    fresh_lines = new.get("storylines", {})
    for slug, v in fresh_lines.items():
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+){0,5}", slug):
            problems.append(f"storylines: {slug!r} should be a few lowercase words joined by hyphens")
        elif not (isinstance(v, dict) and 2 <= len(str(v.get("name", ""))) <= 40 and v.get("about")):
            problems.append(f"storylines: {slug} needs a name (up to 40 characters) and an about sentence")
        else:
            old = known.get(slug, {})
            known[slug] = {"name": v["name"], "about": str(v["about"])[:240], "started": old.get("started", now), "last": now}
    for i, slug in new.get("lines", {}).items():
        if i not in every:
            problems.append(f"lines: id {i!r} is not in pending.json")
        elif slug not in known:
            problems.append(f"lines: {slug!r} isn't in review/storylines.json; add it under \"storylines\"")
        else:
            dec["lines"][i] = {"line": slug, "at": now}
            known[slug]["last"] = now

    verdicts = {}
    for verdict in ("same", "different"):
        for pair in new.get(verdict, []):
            key = "|".join(sorted(pair))
            if key not in pair_keys:
                problems.append(f"{verdict}: pair {pair} is not in pending.json")
                continue
            verdicts[key] = verdict
    if problems:
        print("PROBLEMS, nothing written (fix review/new.json and run again):\n  " + "\n  ".join(problems))
        sys.exit(1)

    for key, p in pair_keys.items():
        v = verdicts.get(key, "same" if p["currently_merged"] else "different")
        dec["pairs"][key] = {"verdict": v, "at": now}

    for where, cards in groups.items():
        for c in cards:
            for i in c["ids"]:
                dec["reviewed"][i] = {"at": now, "as": moved.get(i, "held" if where == "held" else "shown")}

    cutoff = now - KEEP_DAYS * 86400
    at = lambda v: v["at"] if isinstance(v, dict) else v  # noqa: E731  (older entries are just a time)
    for k in ("reviewed", "promote", "demote", "pairs", "scores", "lines"):
        dec[k] = {i: v for i, v in dec[k].items() if at(v) >= cutoff}
    known = {s: v for s, v in known.items() if v["last"] >= now - KEEP_LINE_DAYS * 86400}
    dec["last_review"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))

    dec_path.write_text(json.dumps(dec, indent=1, sort_keys=True) + "\n")
    line_path.write_text(json.dumps(known, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    tally = {n: sum(1 for v in scores.values() if v == n) for n in (4, 3, 2, 1)}
    print(f"promoted {len(new.get('promote', []))}, demoted {len(new.get('demote', []))}, "
          f"pairs changed {sum(1 for k, v in verdicts.items() if v != ('same' if pair_keys[k]['currently_merged'] else 'different'))}, "
          f"scored {tally}, storylines tagged {len(new.get('lines', {}))} ({len(fresh_lines)} new), "
          f"marked {len(every)} stories and {len(pair_keys)} pairs reviewed")


if __name__ == "__main__":
    main()
