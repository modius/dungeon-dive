# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Automated sync of The Dungeon Dive YouTube channel (`UCKW6yMwL_aEu83g6DdjVfxw`) to the [dungeondive.quest](https://dungeondive.quest) Discourse forum, with a public dashboard at [modius.io/dungeon-dive](https://modius.io/dungeon-dive/). Python scripts do the wire work; Claude Code skills orchestrate them, write commit messages, and compose Keeper posts in voice. **Skills are the primary interface — direct script invocation is for debugging.**

## Skill-driven workflow (the common path)

Run from a Claude Code session in this repo:

1. **`/refresh`** — classifies new videos, pulls fresh analytics (taxonomy, engagement), records the view history, and rebuilds the showcase and insights pages. Cheap (~1 min, 0.2% YouTube quota). Run before `/plan-batch` so signals are current. A nightly routine runs it too.
2. **`/plan-batch`** — proposes 2–4 candidate batches; on user pick, writes explicit `video_ids` slates into `series_queue.json`. **Never imports.**
3. **`/import`** — drains the queue: fetch, transcribe, post per-video, compose Keeper update, update dashboards, commit, push. **One Keeper post per run.**

If the queue is already populated, skip `/plan-batch`. If queue is empty AND no priority videos in last 14 days, `/import` notes "queue empty — run /plan-batch" in CHANGELOG and hands the idle fetch budget to **`/backfill-transcripts`** (up to 10 imported videos missing from `archive/transcripts/`; nothing is posted).

Utility skills: `/fetch-stats`, `/analyze`, `/channel-insights` (subsets of `/refresh`); `/repair` for incremental data fixes; `/backfill-transcripts` to recover missing archive transcripts (also run by `/import` on idle days).

Skill definitions live in `.claude/skills/*/SKILL.md`. Read them when modifying behaviour — `import/SKILL.md` is the most prescriptive.

## Architecture: state files are the contract

The system is mostly stateless scripts coordinating around a few JSON files. Understanding what each owns is essential:

| File | Owner | Role | Committed? |
|------|-------|------|------------|
| `video_index.json` | source of truth | every video's status (`pending`/`imported`/`skipped`/`no_transcript`), Discourse topic ID, timestamps | **yes** |
| `series_queue.json` | `/plan-batch` writes, `/import` drains | active_series with explicit `video_ids`, completed_series log, rotation_index | **yes** |
| `youtube_stats.json` | `/fetch-stats` | engagement data; volatile | **no** (gitignored) |
| `transcript_analytics.json` | `/analyze` | per-video taxonomy tags; computed | **no** (gitignored) |
| `video_classification.json` | `/refresh` only | curated per-video subject / format / lane / theme / solo / series, judged by Claude from the title and summary; validated by `classify_videos.py` | **yes** |
| `stats_history/YYYY-MM.csv` | `/refresh` only | thinned daily view history (daily under 90 days old, weekly after); the only source of launch curves and evergreen rates | **yes** (un-ignored from `*.csv`) |
| `year_review_notes.json` | hand-curated | stories, Top 10 lists, verbatim quotes and dated forum counts for the year-in-review page, keyed by year; no skill writes it | **yes** |
| `config.json` | user | API keys (YouTube, Discourse) | **no** (gitignored) |
| `pending_imports/`, `ready_to_post/` | transient working dirs | transcript + post staging | **no** (gitignored except `.gitkeep`) |
| `archive/transcripts/`, `archive/posts/` | post-success archive | committed permanent record | **yes** |
| `archive/transcript_backfill.json` | `/backfill-transcripts` | `unavailable` map of imported videos confirmed captionless, so backfill skips them | **yes** |
| `keeper-posts/keeper-*.md` | per-batch Keeper post bodies | committed | **yes** |
| `docs/*.html` | dashboards | `index`/`health` by `update_dashboard.py`; `insights` by `build_insights.py`; `content` (the showcase) by `build_showcase.py`; `year-in-review` by `build_year_review.py` | **yes** |

**Selection logic in `/import` (decision tree, in order):**
1. **Priority** — pending video in last 14 days → ad-hoc batch (cap 12), exit after posting; queue waits one cycle.
2. **Queue drain** — first `videos_per_batch` IDs from `active_series[rotation_index].video_ids`, drift-checked against `video_index.json` (skip non-pending).
3. **Transcript backfill** — log empty-queue note, then invoke `/backfill-transcripts`, which fetches up to `min(10, headroom)` imported-but-untranscribed videos (newest first) into `archive/transcripts/`. Captionless ones go in `archive/transcript_backfill.json` so they aren't retried. A hand-written `post_results_*.json` makes the fetches count against the rate guard. Interactive runs with pending videos prompt for `/plan-batch` instead.
4. **Skip** — nothing to backfill, or headroom < 3: exit.

Priority videos never mutate `series_queue.json`. Interactive user overrides also skip queue mutation.

## Analytics pages (showcase + insights)

`docs/content.html` (**Showcase**) tells the channel's story: year cards, records, milestones, obsessions, rituals, sagas. `docs/insights.html` (**Insights**) makes evidence-backed recommendations. `docs/year-in-review.html` (**Year in Review**) covers one calendar year for the forum community: channel milestones, the Golden Torch winners, the video of the year, how Daniel's Top 10s changed, forum stories, small moments, then the numbers. Its stories are hand-written in `year_review_notes.json`, keyed by year (sections hide when a year has none); everything else is computed (December shows the year in progress; January–November the last full year). Its link-preview tags and image (`docs/images/social-year-2026.jpg`) are also set by hand: replace them each December. All three are templates with one embedded data blob between `// @…-data-begin` / `// @…-data-end` markers, which the builders rewrite. The shared metrics live in `scripts/dashboard_data.py`.

- **Public data only.** There is no YouTube Analytics access (no impressions, CTR, retention or traffic sources). Everything is inferred from public counts, durations, titles, transcripts, the curated classification and `stats_history/`.
- **Compare videos by breakout ratio, never by raw or mean views.** Breakout ratio is views ÷ the median of the ~20 uploads around the video, which cancels video age and channel growth. Views per day come from the history, not from views ÷ age.
- `/refresh` is the single writer of `video_classification.json` and `stats_history/`, so a local run and the nightly never both append to them. `/import` and `/fetch-stats` don't touch either file.

## Post format (CRITICAL — read before editing post-related code)

Per-video Discourse posts (in `ready_to_post/{video_id}_post.json`) MUST use this schema for backdating:

```json
{
  "video_id": "abc123",
  "title": "Video Title",
  "video_date": "2024-06-15T14:00:00Z",
  "body": "https://www.youtube.com/watch?v=abc123\n\n[Summary]\n\n----\n\n[Discussion question]",
  "category": 5
}
```

Use `video_date`, not `created_at`. `batch_post.py` uses `video_date` for backdating.

Body structure: YouTube link → 150–250 word summary → `----` → discussion question. Every post's first mention of Daniel must be **"Daniel (@dungeondive)"** (subsequent mentions just "Daniel"). This applies per-post, not per-batch.

## The Keeper's three voices (don't conflate them)

1. **Per-video summary** (step 8 of `/import`) — analytical, 150–250 words, encourages viewing the video.
2. **Series Keeper update** (queue drain) — atmospheric Vancian wry humour, **target 250–400 words of body prose / hard cap 500, excluding the Exhibit Catalogue** (which scales with batch size), encourages thematic forum browsing. Prose is framing only; the catalogue carries the per-video hooks.
3. **Priority drop** (ad-hoc fresh upload run) — terse alert, **target 100–200 words / hard cap 250**. Linked list of new videos with one short hook each. Close with "planned excavations resume next cycle."

All three sign off:
```
*NNN transcripts • NNN posts archived*

-- The Keeper
*[Witty, thematic one-liner in italics]*
```

`keeper-posts/` holds prior posts — read 2–3 recent ones before composing to stay in voice.

## Commands

```bash
# Setup verification
python3 scripts/test_config.py --config config.json

# Archive integrity (run before/after imports; exit 2 = stop)
python3 scripts/check_integrity.py --config config.json

# Rate limit guard for transcript fetches (exit 1 = skip the run; /import uses --max-videos 15)
python3 scripts/check_rate_limit.py --max-videos 15

# Raw script invocations (skills wrap these — rarely needed manually)
python3 scripts/fetch_channel_videos.py --config config.json --index video_index.json
python3 scripts/batch_fetch_transcripts.py -- VIDEO_ID1 VIDEO_ID2 ...  # `--` guards IDs that start with a hyphen
python3 scripts/batch_post.py --config config.json --input-dir ready_to_post [--dry-run]
python3 scripts/update_dashboard.py --index video_index.json --dashboard docs/index.html
python3 scripts/build_insights.py --index video_index.json --stats youtube_stats.json --analytics transcript_analytics.json --dashboard docs/insights.html
python3 scripts/build_showcase.py --index video_index.json --stats youtube_stats.json --analytics transcript_analytics.json --dashboard docs/content.html
python3 scripts/build_year_review.py [--year 2026]                                         # docs/year-in-review.html
python3 scripts/classify_videos.py {missing --out FILE|apply RECORDS.json|validate|spec}   # curated classification
python3 scripts/stats_history.py {snapshot|summary}                                        # committed view history
python3 scripts/post_reply.py --config config.json --topic-id 1170 --body @keeper-posts/keeper-THEME.md
python3 scripts/repair_data.py {report|schema|rename|cleanup|timestamps|posts|normalize|transcripts} ...
```

Dependencies: `pip3 install -r requirements.txt` (just `requests` and `youtube-transcript-api`).

## Rate limits to respect

- **YouTube transcript API:** a burst of ~12 caption fetches gets the IP blocked for **~24h**, not ~1h (2026-09-07: a 12-video drain, then a single fetch 13h later was refused with `IpBlocked`). `/import` passes `--max-videos 15` to the guard below — the most that has passed in a day — so a full 12-video drain leaves only 3 of headroom for the rest of that window.
- **YouTube Data API:** ~0.2% of daily quota per `/fetch-stats` — safe to run frequently.
- **`check_rate_limit.py`:** enforces a video-count quota per 24h locally (script default 20; `/import` runs it with `--max-videos 15`, the most observed to pass in a day); respect its exit code. The video count is the meaningful unit — a 1-video priority drop and a 12-video drain don't deserve equal weight. Headroom is binding on a slate, but if the guard's listed runs show the shortfall ageing out within ~90 min (up to ~2 h when the trim would split a one-shot and the fetch would land 13–23 h after the last multi-video drain), `/import` waits for the window rather than trimming (see `import/SKILL.md` step 2).
- **Discourse:** no practical limit at current volumes.

## Workflow rules (from SKILL.md, easy to violate)

- Do **not** start generating the next batch of posts while `ready_to_post/` still has unposted files. Sequence is: generate → user runs `batch_post.py` → user confirms → post-batch checklist (index, dashboard, archive).
- Always write post JSON via Python `json.dump()`, never the `Write` tool — escaping bites otherwise.
- `docs/index.html` stores video data as a compact pipe-delimited template literal: `id|title|date|status|topicId` per line in `_raw`. Parse + rewrite in Python; never `sed` it.
- `yearData` counts are **total videos per year**, not just imported. Update from index totals.
- One Keeper post per `/import` run.
- Do not modify `scripts/*.py` unless explicitly asked — skills assume their CLIs are stable.

## What not to commit

`config.json` (API keys), `youtube_stats.json` and `transcript_analytics.json` (volatile/computed), `pending_imports/*` and `ready_to_post/*` (transient staging). `.gitignore` is the authoritative list.

## Key external IDs

- Discourse keeper-thread topic ID for archive updates: **1170** (used by `post_reply.py` for Keeper posts)
- Discourse category for per-video posts: **5** ("The Channel") — taken from `config.json`'s `category_id` by `batch_post.py`, **not** from the post JSON
- **The post JSON's `category` field is not read when posting.** `batch_post.py:52` sets the category from `config.json` alone. The field is a *record* of where the topic lives, so write the same value config uses (5). It was documented as 8 until 2026-08-28 and 698 archived records carried that value; 8 is in fact "Patreon", and nothing ever honoured it. Archived records now hold each topic's real `category_id` — see `/repair`'s `normalize`.
- Category ids in use: 4 Dungeon Diving, 5 The Channel, 6 The Channel/Reviews, 8 Patreon, 10 Digital Dive, 14 Books & Movies. Subcategories exist under The Channel (6, 7, 9, 12, 18).
