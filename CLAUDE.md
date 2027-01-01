# Daily Brief: personal news page

A personal news page for one reader. It combines their RSS feeds (formerly in Feedly) with public replacements for their morning newsletters (NYT Morning Briefing, WaPo headlines, MLB Morning Lineup, The Athletic). Duplicate coverage merges into one card with a link per outlet; rumor, clickbait and minor single-outlet stories are held back. Live at https://sbrown70.github.io/personal-news/.

**No logins, ever.** Everything uses public feeds; the reader logs in on the news sites themselves when they click through. Don't add anything that needs credentials, API keys or GitHub secrets without asking. The one exception, which the reader chose: optional read-state sync uses a GitHub token kept only in each browser, writing to their private `daily-brief-state` repo (see SYNC.md).

**This repo and the page are public; `daily-brief-state` is private.** What the reader follows, opens, asks about or saves, and the morning brief itself, live only in the private repo. Never copy any of it here, into a commit message or into a build log.

## How it works

| Piece | What it does |
|---|---|
| `.github/workflows/build.yml` | Started by `pacer.yml`, by a 15-minute schedule GitHub mostly skips, on every push to `main`, and from Fetch now: tests (on a push), runs `build.py`, opens the page in Chrome (`tests/page_check.py`), publishes `site/` to GitHub Pages, and retries a failed deploy once. |
| `.github/workflows/pacer.yml` | Keeps time: starts a build, waits 30 minutes on the `pacer` environment's wait timer (a repo setting), starts itself again. Skips 1 to 5 AM. Without the timer it stops after one round. |
| `build.py` | Fetches feeds → filters (opinion, cooking, wellness) → holds back rumors and clickbait → merges duplicates (sentence embeddings + TF-IDF) → gates single-outlet stories → applies the Claude review (promotions, scores, running stories) → writes `site/index.html` + `site/items.json`. Stops without publishing if the last build's stories can't be loaded or more than half would vanish (`START_FRESH=1`, or the workflow's start_fresh box, overrides). |
| `sources.yaml` | All feeds and all rules: sections, `gate`, `rumor_rules`, `drop_titles`, `only_authors`, `exclude_titles`, `standalone` (analysis keeps its own card), `companion_of` (Axios and Semafor: their link comes first on a card only when NYT or WaPo covered the story; they never count as an outlet, supply the headline or stand on their own), `pass_authors`, `pass_keywords`, shared `selection` patterns, merge threshold. Comments explain each field. |
| `dashboard.py` + `dashboard.yaml` | The Dashboard tab's data, fetched each build: sports from ESPN's `site.web.api.espn.com` (the plain `site.api.espn.com` refuses GitHub), weather from Open-Meteo, VOO/Dow/Nasdaq from CNBC (and Yahoo for YTD bases). All keyless. Weather and quotes also refresh live in the browser (both send CORS headers); the build's copy is the fallback. A failed source only empties its panel. |
| `watercooler.py` + `watercooler.yaml` | The Water cooler tab's data, fetched each build: local news (station and paper feeds, Google News searches), ESPN records and headlines for the Detroit and Michigan teams, national sports (playoff games from ESPN, headlines several outlets have, and the calendar of major events in `big_sports`), Google Trends searches, National Weather Service warnings. Its stories stay on that tab: no gate, no review, not in `items.json`. The page words the sentences from the data; Claude writes none of it. The area is "metro Detroit / Oakland County": never put the reader's town or ZIP code in this repo. |
| `templates/index.html` | The page. Tabs: Dashboard (opens first on every visit; Brief / Unread / Saved), Water cooler, Top Stories, Following, Read later, Everything, sections, Promoted, Demoted, Held back, Feeds. Read state and Read later (a saved copy of each story, kept until removed) live in the browser's local storage; everything syncs through the private repo if the reader set it up, or Read later alone by copy-pasting a code. |
| `BRIEFING.md` + `briefing.yaml` | Instructions for the 7:30 AM session (refresh, review, morning brief, follow-up questions), and the outlets Claude may read in full. |
| `tools/brief_data.py`, `tools/save_brief.py`, `tools/follow.py`, `tools/habits.py` | The briefing's tools: gather stories and matching free articles; check and save the brief to the private repo; follow or drop a story; what the reader opens. They need `daily-brief-state` cloned next to this repo. Working files go in `brief/` (never committed). |
| `REVIEW.md` | Instructions for the Claude review (the editor pass) and the weekly overrides tidy. |
| `review/decisions.json` | Claude's verdicts (promote, demote, scores, running-story tags, pair merges, what's been reviewed). `review/storylines.json` names the running stories. Written only by `tools/apply_review.py`. |
| `review/overrides.json` | The reader's own corrections: `themes` (standing taste rules), `keep` / `hide` (story ids). The reader's choices beat Claude's. |
| `tools/review_data.py` | Pulls what the latest build wants reviewed (the `REVIEWDATA` line in its log) into `review/pending.json`. |
| `tools/apply_review.py` | Merges `review/new.json` verdicts into `review/decisions.json`. |
| `tools/find_story.py` | Finds a story's id by headline words (from the `CARDINDEX` line in the latest build log). |
| `tools/override.py` | Adds a `keep` / `hide` override. |
| `tools/probe.py` + `.github/workflows/debug.yml` | Debugging: probe URLs from GitHub's servers, or dump stories and vectors for tuning. |
| `tests/` | `fixture_build.py` (offline build against made-up feeds, checks the result), `test_build.py` (safeguards, review tool), `page_check.py` (opens a built page in Chrome). |

## Working in a cloud session: what you can and can't reach

- **Use the `personal-news` cloud environment.** It allows the published page (sbrown70.github.io) and the outlets in `briefing.yaml`. Other news sites, and Hugging Face, are blocked; so is everything news-related in the Default environment. Sites that tell Claude to stay out are left out on purpose: don't add them or work around it.
- **GitHub works through `gh`**, and GitHub Actions runners have open internet. To test anything network-related, run it on Actions and read the log:
  - Rebuild now: `gh workflow run build.yml -R sbrown70/personal-news --ref main`, then `gh run watch <id>`.
  - Read a run's log: `gh run view <id> -R sbrown70/personal-news --log` (or `gh api repos/sbrown70/personal-news/actions/jobs/<job id>/logs`).
  - Probe a URL from GitHub's servers: `gh workflow run debug.yml -R sbrown70/personal-news --ref main -f urls="<url> <url>"`. The log shows the CORS header (can the browser fetch it?) and an outline of a JSON reply; `<url>#a.0.b` zooms into one part.
  - Check the Dashboard's data: `gh workflow run debug.yml -R sbrown70/personal-news --ref main -f dashboard=true`, then read the `[dash]` lines. Its `DASHJSON` line can refresh `tests/dash_sample.json`.
  - Build artifacts **can't** be downloaded here (their storage host is blocked); everything you need is printed to the log.
- **Local test without network:** `python3 tests/fixture_build.py && python3 tests/test_build.py`, then `python3 tests/page_check.py <out_dir>/index.html`.

## Git

The site builds only from `main`. Your session may start on its own `claude/...` branch: that's fine, but **push with `git push origin HEAD:main`** (after `git pull --ff-only origin main`), or the change never reaches the site. If that push is refused, push your branch and tell the reader it needs merging. Never commit `review/pending.json`, `review/new.json` or anything in `brief/`.

## Common requests

- **"Update", "refresh", "do an update now", "run the review"**: use the `/update` skill. Rebuild with fresh feeds, then do the Claude review (REVIEW.md), so the page has the latest news and the reviewer's pass on it.
- **"Keep / show / hide / un-demote <story>"**: use the `/override` skill.
- **Change what the reviewer considers important**: edit `REVIEW.md` (general guidance) or the `themes` in `review/overrides.json` (the reader's taste rules, which win).
- **"Do my brief", "run the briefing"**: follow BRIEFING.md.
- **"Follow <story>"**: `python3 tools/follow.py add "<name>"`. Running stories offered on the page come from the review.
- **Add or remove a source**: edit `sources.yaml`. Probe a new feed URL with the debug workflow first, then push and check the build log line `[ok ] <name>: N kept`. Sites that block GitHub (ESPN, Automotive News) can go through a Google News search feed (`google_news: true`). Slow-posting sources need `retention_hours`.
- **Too much or too little merging**: `similarity_threshold` / `lexical_weight` in `sources.yaml` (tuned on ~350 labelled pairs; each build logs pairs near the cutoff).
- **Dashboard teams, weather location, tickers**: `dashboard.yaml`. Team ids are ESPN's (abbreviation for pro teams, number for college and MLS). `detail: true` gets the bigger card with games back and playoff odds (MLB odds from ESPN standings, NFL from ESPN's FPI).
- **Water cooler teams, local feeds, what counts as nearby or as routine crime**: `watercooler.yaml`. Check its data with `gh workflow run debug.yml -R sbrown70/personal-news --ref main -f cooler=true`; `teams`, `trends`, `alerts` and `playoffs` (under `big`) from its `COOLERJSON` line refresh `tests/cooler_sample.json`.
- **Water cooler's Big in sports**: `big_sports` in `watercooler.yaml`. Playoff games appear by themselves; the major events (Super Bowl, Masters and so on) are a dated list. Check dates on the web before adding any, and add the next year's each autumn.
- **A source is too noisy**: give it `gate: true`, plus `rumor_rules`, `drop_titles` or `pass_keywords` as needed.

## Scheduled work

- **Daily Brief morning**: starts at 7:12 AM Eastern, ready about 7:30. A small "Daily Brief starter" session wakes up and starts a fresh session on Sonnet 5.6 at high effort (the reader's choice; the model is set in the scheduled task's prompt. Only the conversation that created the task can edit it; elsewhere, make a new task and delete the old one when the reader asks), which follows BRIEFING.md. A fresh one each day keeps its context to that day's news, and it stays open for the reader's questions.
- **No separate reviews** (the reader's choice). The morning session does the day's only review, and on Sundays it also tidies the overrides. Later stories go by the rules alone until the next morning, or until the reader asks for an update.
- It runs on the reader's Claude plan, not an API key. The reader can pause it under scheduled tasks in claude.ai. **Run now doesn't work for it**: it opens a new, empty session instead of waking the right one. To redo a brief or a review, ask in any session on this repo ("run the briefing", "update").

## Reader's preferences, in brief

The reader wants a morning-briefing page: consequential news, without filler. They like brief, structured write-ups (Axios, Semafor) but don't want more stories from them: those links only attach to NYT/WaPo stories and come first on the card, under the NYT/WaPo headline. They're fine with light or quirky stories that earned their place (covered by two outlets, or in WaPo's The 7). Baseball: completed transactions, injuries, labor, and major features or exclusives yes; rumors and speculation no. Their analysis comes from FanGraphs, Baseball Prospectus, Tom Tango, the Statcast writers (David Adler, Mike Petriello), Eno Sarris and Jesus Cano (Braves beat). GM Authority: company-level news and every new-vehicle debut (any market) yes; marketing, deals and launches of existing models abroad no. They skip Econvitals on purpose (it's a standalone dashboard). See REVIEW.md and `review/overrides.json` for the details.
