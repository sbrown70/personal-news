#!/usr/bin/env python3
"""Open a built page in headless Chrome and make sure it isn't blank or broken.

    python3 tests/page_check.py site/index.html

Exits 1 only if the page really fails twice. If there's no Chrome to check with, it says so and passes.
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def dom(chrome: str, page: Path) -> str:
    with tempfile.TemporaryDirectory() as profile:
        return subprocess.run(
            [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={profile}",
             "--window-size=1300,1600", "--virtual-time-budget=3000", "--dump-dom", page.resolve().as_uri()],
            capture_output=True, text=True, timeout=90).stdout


def problems(page: Path, out: str) -> list[str]:
    data = json.loads(re.search(r"const DATA = (.*?);\n", page.read_text()).group(1))
    bad = []
    if 'data-ready="1"' not in out:
        bad.append("the page's script didn't finish")
    want = min(8, len(data["clusters"]))
    main = out[out.find('<main id="main"'):]
    seen = sum(html.escape(c["title"], quote=False) in main for c in data["clusters"])
    if seen < want:
        bad.append(f"only {seen} of {len(data['clusters'])} headlines appear")
    return bad


def main() -> None:
    page = Path(sys.argv[1])
    names = [os.environ.get("CHROME"), "google-chrome", "chromium", "chromium-browser", "/opt/pw-browsers/chromium"]
    chrome = next((c for c in map(lambda n: n and shutil.which(n), names) if c), None)
    if not chrome:
        print("::warning::No Chrome here, so the page wasn't opened before publishing.")
        return
    bad = []
    for _ in range(2):
        try:
            bad = problems(page, dom(chrome, page))
        except subprocess.TimeoutExpired:
            bad = ["the browser timed out"]
        if not bad:
            print("The page opens and shows its headlines.")
            return
    print("::error::The new page looks broken, so it wasn't published: " + "; ".join(bad))
    sys.exit(1)


if __name__ == "__main__":
    main()
