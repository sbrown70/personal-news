#!/usr/bin/env python3
"""Follow or drop a story for the reader, when they ask in a chat instead of on the page.

    python3 tools/follow.py                       # list what they follow
    python3 tools/follow.py add "FCA bankruptcy"  # start following
    python3 tools/follow.py drop fca-bankruptcy   # stop
"""
import json
import sys
import time

import state_repo as sr


def main() -> None:
    sr.pull()
    state = sr.load("state.json", {"v": 1})
    follows, gone = state.setdefault("follows", {}), state.setdefault("followsGone", {})
    now = time.time()
    if len(sys.argv) == 3 and sys.argv[1] == "add":
        name = sys.argv[2].strip()[:60]
        fid = sr.slug(name)
        lines = json.loads(p.read_text()) if (p := sr.ROOT / "review" / "storylines.json").exists() else {}
        line = fid if fid in lines else next((s for s, v in lines.items() if v["name"].lower() == name.lower()), "")
        follows[line or fid] = {"u": now, "t": now, "name": name, "line": line, "seeds": [], "seen": 0}
        gone.pop(line or fid, None)
        message = "Follow a story"
    elif len(sys.argv) == 3 and sys.argv[1] == "drop" and sys.argv[2] in follows:
        del follows[sys.argv[2]]
        gone[sys.argv[2]] = now
        message = "Stop following a story"
    elif len(sys.argv) > 1:
        sys.exit(__doc__)
    else:
        message = ""
    for fid, f in follows.items():
        print(f"  {fid}: {f['name']}")
    if message:
        # Same layout the page writes, so the browser's next sync doesn't see a change.
        (sr.STATE / "state.json").write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")))
        sr.push(message)
        print("Saved. It shows on the page the next time it's opened.")


if __name__ == "__main__":
    main()
