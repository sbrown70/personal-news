#!/usr/bin/env python3
"""What the reader opened and what they cleared without opening (private; for the monthly taste check).

    python3 tools/habits.py

Reads `opens` and `clears` from the private repo. Print only; never copy the output into this repo.
"""
import time
from collections import Counter, defaultdict

import state_repo as sr


def main() -> None:
    sr.pull()
    state = sr.load("state.json", {})
    opens, clears = state.get("opens", {}), state.get("clears", {})
    days = sorted({d for dev in clears.values() for d in dev} | {time.strftime("%Y-%m-%d", time.localtime(o["t"])) for o in opens.values()})
    if not days:
        print("Nothing logged yet.")
        return
    span = (time.time() - time.mktime(time.strptime(days[0], "%Y-%m-%d"))) / 86400
    print(f"{len(opens)} stories opened over {span:.0f} days (since {days[0]}). {'Enough to propose changes.' if span >= 28 and len(opens) >= 60 else 'Too early: wait for 28 days and 60 opens.'}")
    stats = defaultdict(Counter)
    for o in opens.values():
        for k in (("outlet", o["o"]), ("section", o["s"]), ("score", str(o.get("sc") or "-"))):
            stats[k]["opened"] += 1
    for dev in clears.values():
        for counts in dev.values():
            for key, n in counts.items():
                outlet, section, score, how = key.split("|")
                for k in (("outlet", outlet), ("section", section), ("score", score)):
                    stats[k]["cleared" if how == "one" else "cleared in bulk"] += n
    for kind in ("section", "outlet", "score"):
        print(f"\nBy {kind} (opened / cleared one by one / cleared in bulk):")
        for (k, name), c in sorted(stats.items(), key=lambda kv: -kv[1]["opened"]):
            if k == kind:
                seen = c["opened"] + c["cleared"]
                print(f"  {name:22s} {c['opened']:4d} / {c['cleared']:4d} / {c['cleared in bulk']:4d}" + (f"   {100 * c['opened'] // seen}% opened" if seen >= 10 else ""))
    print("\nOpened:")
    for o in sorted(opens.values(), key=lambda o: -o["t"])[:250]:
        print(f"  {time.strftime('%m-%d', time.localtime(o['t']))} [{o['o']}, {o['s']}] {o['h']}")


if __name__ == "__main__":
    main()
