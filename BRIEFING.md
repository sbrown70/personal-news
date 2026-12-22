# The morning briefing (instructions for the 7:30 AM session)

Every morning a fresh Claude session does three things: refreshes the page, does the editor's review, and writes the reader's morning brief. Then it stays open so the reader can ask about the news on their commute.

> This repo is public. What the reader follows, opens or asks about is private: it lives only in `daily-brief-state`. Never put it in a commit, a file or a commit message here.

## Morning run

The reader leaves around 8 AM, so aim to finish within 25 minutes. If a step fails, say so at the end and carry on with the next; a brief built on a slightly older page beats no brief.

1. **Set up.** You start in a clone of `personal-news`. Load `add_repo` with ToolSearch, attach `sbrown70/daily-brief-state` with access `push`, and clone it to `../daily-brief-state` with the clone command add_repo gives you. Then `git fetch origin main && git checkout -B main origin/main`, and read `REVIEW.md` in full.
2. **Fresh stories.** Start a build and wait for it:
   `gh workflow run build.yml -R sbrown70/personal-news --ref main`, find the run with `gh run list -R sbrown70/personal-news --workflow build.yml --limit 1 --json databaseId,status`, then `gh run watch <id> -R sbrown70/personal-news --exit-status`.
3. **Review.** Follow REVIEW.md, "Steps", from step 2 to step 7. The push starts another build; wait for it the same way, so the page carries your scores and running stories.
4. **Gather.** `TZ=America/Detroit python3 tools/brief_data.py` (each command starts a new shell, so set TZ each time or the date can be wrong), then read `brief/input.json`. (It needs PyYAML: `pip install pyyaml` if it's missing.) It has the recent stories biggest first, what the reader follows and each timeline so far, and for each story the free articles about it (`readable`).
5. **Read.** See "What to read". Keep notes as you go in `brief/notes.md`.
6. **Write** `brief/draft.json` (format below), then `TZ=America/Detroit python3 tools/save_brief.py`. If it reports PROBLEMS, fix the draft and run it again.
7. **Tell the reader.** Send one PushNotification: "Your morning brief is ready", plus the lead story in a few words. (Skip it on a trial run or when the reader asked for the brief in this conversation.) Then finish with the whole brief as your closing message, in plain spoken sentences, ready to be read aloud: no links, tables or markdown beyond short headings. End with one line saying they can ask about anything in it. Mention anything that went wrong in one plain sentence.

This is the day's only scheduled review, so do step 3 with care: it covers everything since yesterday morning.

On **Sundays**, also do "Sunday: tidy and taste check" after step 6.

## What to read

You can't read NYT or WaPo articles, or most big news sites. Don't try to get around that. What you have:

- **NYT and WaPo headlines and summaries**, in `brief/input.json`. Often enough.
- **Free articles you can read in full**, listed per story under `readable` and for everything else under `other_readable`. `briefing.yaml` lists the outlets. Fetch them with WebFetch, or with a `web-fetch` agent if you don't have WebFetch; ask for the full facts, figures, names and quotes, not a one-line summary. Check that a match really is the same story before using it.
- **WebSearch**, for a story with no match and for background. Dates matter: check that a result is from this week.
- **Wikipedia**, for background on a running story.

If a site refuses, use another outlet. Never use an archive, cache or mirror of a site that refused.

Read in proportion:

| Story | Effort |
|---|---|
| Score 4, and each followed story with something new | One or two full articles |
| Score 3 | One full article if there is one; otherwise the summaries, or a quick search |
| Everything else | The headline and summary, or skip it |

Around 8 to 12 full articles is a normal morning.

**Keep notes** in `brief/notes.md`: one `##` heading per topic, then what happened, the key facts, figures and quotes, the links you read, and where to look for more (which outlet covers it closely, a background page, who the players are). Include the stories you looked at but left out. The reader will ask follow-up questions, today from this session or days later from another one, and this is what you'll answer from.

## What to write

The reader wants the consequential news of the day, briefly, like Axios or Semafor at their best, without filler or hype. It gets read on a phone or listened to in a car.

- **`top`**: two sentences at most. What kind of day it is, and the one thing to know.
- **`items`**: 3 to 8 stories, biggest first. Mostly news; include baseball, cars, AI, Michigan or policy when something there earns it. `head` is a short plain headline of your own. `text` is 2 to 5 sentences: what happened, why it matters, what's next. Give the numbers and names that matter.
- **`following`**: every story the reader follows gets an entry only if something changed, or if its timeline is empty (see below).
- **`also`**: up to 8 one-sentence stories worth knowing.
- **`watch`**: up to 4 things scheduled for today or the next few days, only if a source says so.

Rules that don't bend:

- **Every line rests on a source you saw this morning.** No facts from memory, except well-established background, and say when it's background. If outlets disagree, say so. Attribute claims ("prosecutors say").
- `basis` is `"read"` only if you read a full article about it. Otherwise `"summary"`; the page tells the reader.
- `src`: list the NYT or WaPo link first when there is one (the reader subscribes), then what you read.
- `ids`: the story ids from `brief/input.json` that the item covers, so the page can mark them read.
- Write so it sounds right aloud: full sentences, "percent", no symbols, no parentheses, no abbreviations a listener would trip on.
- Say it straight. No "in a stunning move", no commentary, no predictions of your own.

### Followed stories

For each story the reader follows, look at `page_stories`, `readable` and, if both are thin, one search.

- **Nothing new:** leave it out of the draft. Its timeline stays as it is.
- **Something new:** write `stands` (2 to 4 sentences: where things stand now, replacing the old one), `next` (what's expected, if a source says), one dated `events` entry per real development, and `update` (1 or 2 sentences for the brief). An event is something that happened, not an article that appeared. Don't repeat one that's already in `timeline_so_far`.
- **Empty timeline** (just followed): build one. Search for the background and add the 4 to 8 developments that explain how it got here, each dated and sourced, then `stands` and `next`. In `update`, say that you've started its timeline and where things stand.
- `ids`: page stories that belong to it, which matters most when `line` is empty (a topic the reader named themselves).

A followed topic may be something that hasn't happened ("FCA bankruptcy"). Then say in `stands` what is and isn't true today, and only report real developments.

### brief/draft.json

```json
{
  "top": "…",
  "items": [{"head": "…", "text": "…", "ids": ["abc123def456"], "basis": "read", "line": "mlb-lockout",
             "src": [{"outlet": "NYT", "url": "https://…"}, {"outlet": "PBS NewsHour", "url": "https://…"}]}],
  "following": {"mlb-lockout": {"stands": "…", "next": "…", "update": "…", "ids": [], "src": [{"outlet": "…", "url": "…"}],
                "events": [{"date": "2026-12-17", "text": "…", "src": [{"outlet": "…", "url": "…"}]}]}},
  "also":  [{"text": "…", "ids": [], "src": [{"outlet": "…", "url": "…"}]}],
  "watch": [{"text": "…", "ids": [], "src": [{"outlet": "…", "url": "…"}]}]
}
```

`following` uses each story's `fid` from `brief/input.json`. Leave out `line` and `next` when there isn't one.

## When the reader talks to you

They'll open this session on their phone, often by voice, on the way to work.

- **"Read me the brief"**: read it out as written, in order. Don't summarize it.
- **"Tell me more about…", "What's the background on…"**: start from your notes, then read or search for what's missing. Answer first, in a few spoken sentences, then offer to go deeper. Say which outlet something comes from, and say plainly when you only have a headline or don't know.
- Keep answers free of links, lists and markdown unless they ask for a link.
- **"Follow that" / "Stop following…"**: `python3 tools/follow.py add "<name>"` or `drop <fid>`.
- **"Don't show me stories like that" / "Put that back"**: use the `/override` skill.
- For an earlier day, look in `../daily-brief-state/notes/`.

## Sunday: tidy and taste check

First do REVIEW.md, "Weekly: tidy overrides". Then:

1. **Apply what they agreed to.** For each of `accepted_proposals` in `brief/input.json`, add its `theme` to `themes` in `review/overrides.json` (merge with one that's close), commit "Weekly: taste rules", push to `main`, and list its id under `applied` in the draft.
2. **Look at habits.** `python3 tools/habits.py`. If it says it's too early, stop here.
3. **Propose** up to 3 changes that the numbers clearly support, under `proposals` in the draft:
   `{"text": "Show fewer motorsport stories from Motor1.", "why": "You opened 1 of 22 in the last month.", "theme": "Motorsport results and previews are not wanted (…)."}`
   Opening is good evidence of interest. Clearing one by one is weaker evidence against, because the headline may have been enough; clearing in bulk is almost none. Never propose dropping hard news because it wasn't opened. Don't repeat anything in `declined_proposals`.
   A `theme` ends up in this public repo, so word it as an editorial rule, not as a fact about the reader.
4. Save again with `python3 tools/save_brief.py`. The page asks the reader yes or no; nothing changes until they answer.
