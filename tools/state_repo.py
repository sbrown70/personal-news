"""The reader's private daily-brief-state repo, as the briefing tools see it.

It must be cloned next to this repo (../daily-brief-state). Its files:
  state.json      written by the reader's browsers: read marks, saved stories, `follows`, `opens`, `clears`, `answers`
  brief.json      the latest morning brief (written by tools/save_brief.py; the page shows it)
  following.json  a dated timeline for each followed story (same)
  proposals.json  suggested taste rules waiting for a yes or no on the page (same)
  notes/          what the briefing read each day, by topic, for follow-up questions
Nothing in it may be copied into this public repo.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT.parent / "daily-brief-state"


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(STATE), *args], check=check, capture_output=True, text=True)


def pull() -> None:
    if not (STATE / ".git").exists():
        sys.exit(f"The private repo isn't here. Attach sbrown70/daily-brief-state (add_repo, access push) and clone it to {STATE}.")
    git("fetch", "-q", "origin", "main")
    git("rebase", "-q", "origin/main")


def load(name: str, default):
    p = STATE / name
    return json.loads(p.read_text()) if p.exists() else default


def dump(name: str, data) -> None:
    p = STATE / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def push(message: str) -> bool:
    """Commit and push. The reader's browsers save here too, so rebase and retry when they got in first."""
    git("add", "-A")
    if not git("status", "--porcelain").stdout.strip():
        return False
    git("commit", "-q", "-m", message)
    for wait in (0, 2, 5, 10):
        time.sleep(wait)
        git("fetch", "-q", "origin", "main")
        if git("rebase", "-q", "origin/main", check=False).returncode:
            git("rebase", "--abort", check=False)
            sys.exit("Couldn't combine this with changes made meanwhile; nothing was pushed. Pull and save again.")
        if git("push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
            return True
    sys.exit("The push to daily-brief-state kept failing; nothing reached the page.")


def slug(name: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", name.lower())[:6]) or "story"
