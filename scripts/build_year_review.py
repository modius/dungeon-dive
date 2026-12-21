#!/usr/bin/env python3
"""
Build docs/year-in-review.html — one calendar year of The Dungeon Dive.

Two stories side by side: the channel's year (what Daniel uploaded, what broke
out, what he kept coming back to, how the back catalogue kept earning) and the
archive's year (forum topics posted, the Keeper's themed expeditions).

Same rules as the other dashboards: public data only, and videos are compared
by breakout ratio or by views at a fixed age, never by raw views alone — a
January upload has had eleven more months to collect views than a December one.

Inputs: video_index.json, youtube_stats.json, transcript_analytics.json,
video_classification.json, stats_history/, archive/transcripts/,
series_queue.json.

Usage:
    python3 scripts/build_year_review.py [--year 2026] [--dashboard docs/year-in-review.html] [--dry-run]
"""

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

import dashboard_data as dd
import stats_history
from build_showcase import LANE_GROUPS, FORMAT_GROUPS, is_content, load_transcripts, subject_key

DATA_RE = re.compile(r"(// @year-data-begin\n).*?(\n// @year-data-end)", re.S)
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def lane_group(v):
    lane = v["cls"].get("lane")
    for key, _, members in LANE_GROUPS:
        if lane in members:
            return key
    return None


def format_group(v):
    fmt = v["cls"].get("format")
    for key, _, members in FORMAT_GROUPS:
        if fmt in members:
            return key
    return None


def build_totals(year_vs, prev_vs, transcripts):
    def summary(vs):
        stats = [v for v in vs if v["has_stats"]]
        return {
            "uploads": len(vs),
            "hours": round(sum(v["duration"] for v in stats) / 3600),
            "minutes_median": round(dd.median([v["duration"] / 60 for v in stats if v["duration"]]) or 0),
            "views": sum(v["views"] for v in stats),
            "likes": sum(v["likes"] for v in stats),
            "comments": sum(v["comments"] for v in stats),
            "words": sum(len(transcripts[v["id"]].split()) for v in vs if v["id"] in transcripts),
        }
    return {"this": summary(year_vs), "prev": summary(prev_vs) if prev_vs else None}


def build_channel_views(videos, year):
    """Channel-wide views gained across the year's full snapshots.

    Old videos are recorded weekly, so only full-snapshot dates have the whole
    channel; between them the total would count only the young videos.
    """
    dates = [d for d in dd.full_snapshot_dates(videos) if d.year == year]
    if len(dates) < 2:
        return None
    totals = [sum((stats_history.views_at(v["history"], d) or 0) for v in videos) for d in dates]
    per_day = []
    for (d0, t0), (d1, t1) in zip(zip(dates, totals), zip(dates[1:], totals[1:])):
        per_day.append({"date": d1.isoformat(), "per_day": round((t1 - t0) / max(1, (d1 - d0).days))})
    # Back catalogue: everything published before the year, over the same span.
    first, last = dates[0], dates[-1]
    gains = []
    for v in videos:
        if v["date"].year >= year or not v["history"]:
            continue
        a, b = stats_history.views_at(v["history"], first), stats_history.views_at(v["history"], last)
        if a is not None and b is not None:
            gains.append((b - a, v))
    gains.sort(key=lambda g: -g[0])
    back_total = sum(g for g, _ in gains)
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "start_total": totals[0],
        "end_total": totals[-1],
        "gained": totals[-1] - totals[0],
        "per_day": per_day,
        "back_catalogue": {
            "gained": back_total,
            "videos": len(gains),
            "earning": sum(1 for g, _ in gains if g >= 1000),
            "top": [dd.ref(v, gained=g, lane=dd.lane_label(v["cls"].get("lane"))) for g, v in gains[:10]],
        },
    }


def build_spotlight(videos, year_vs):
    """The year's most-watched upload, with its place in channel history."""
    stats = [v for v in year_vs if v["has_stats"]]
    if not stats:
        return None
    top = max(stats, key=lambda v: v["views"])
    by_views = sorted((v for v in videos if v["has_stats"]), key=lambda v: -v["views"])
    by_ratio = sorted((v for v in videos if v.get("ratio") is not None), key=lambda v: -v["ratio"])
    curve = [{"date": d.isoformat(), "views": views} for d, views, _, _ in top["history"]]
    return dd.ref(top,
                  rank_views=by_views.index(top) + 1,
                  rank_ratio=(by_ratio.index(top) + 1) if top in by_ratio else None,
                  runner_up=dd.ref(by_views[1]) if by_views[0] is top and len(by_views) > 1 else None,
                  likes=top["likes"], comments=top["comments"],
                  day7=top["launch"].get(7), day30=top["launch"].get(30),
                  curve=curve)


def build_top(year_vs, n=10):
    stats = sorted((v for v in year_vs if v["has_stats"]), key=lambda v: -v["views"])
    return [dd.ref(v, day7=v["launch"].get(7), day30=v["launch"].get(30), age=v["age"],
                   lane=dd.lane_label(v["cls"].get("lane"))) for v in stats[:n]]


def build_breakouts(year_vs, exclude, n=6):
    pool = sorted((v for v in year_vs if v.get("ratio") is not None and v["id"] not in exclude),
                  key=lambda v: -v["ratio"])
    return [dd.ref(v, lane=dd.lane_label(v["cls"].get("lane"))) for v in pool[:n] if v["ratio"] >= 1.5]


def build_fast_starts(year_vs, n=6):
    pool = sorted((v for v in year_vs if 7 in v["launch"]), key=lambda v: -v["launch"][7])
    return {
        "measured": len(pool),
        "median_day7": int(dd.median([v["launch"][7] for v in pool])) if pool else None,
        "items": [dd.ref(v, day7=v["launch"][7]) for v in pool[:n]],
    }


def build_months(year_vs):
    by = defaultdict(list)
    for v in year_vs:
        by[v["date"].month].append(v)
    out = []
    for m in range(1, 13):
        vs = by.get(m, [])
        stats = [v for v in vs if v["has_stats"]]
        top = max(stats, key=lambda v: v["views"]) if stats else None
        lanes = Counter(lane_group(v) for v in vs if lane_group(v))
        out.append({"month": m, "uploads": len(vs), "lanes": dict(lanes), "top": dd.ref(top) if top else None})
    return out


def build_mix(year_vs, before_vs, groups, keyfn):
    def share(vs):
        c = Counter(keyfn(v) for v in vs if keyfn(v))
        n = sum(c.values()) or 1
        return {k: round(c[k] / n, 4) for k, _, _ in groups}, c
    this, counts = share(year_vs)
    before, _ = share(before_vs)
    return [{"key": k, "label": label, "count": counts[k], "share": this[k], "before": before[k]}
            for k, label, _ in groups]


def build_subjects(videos, year, year_vs):
    counts = Counter(subject_key(v) for v in year_vs if subject_key(v))
    seen, new = set(), []
    for v in videos:
        k = subject_key(v)
        if not k or k in seen:
            continue
        seen.add(k)
        if v["date"].year == year:
            new.append(dd.ref(v, subject=k))
    return {
        "top": [{"name": k, "count": c} for k, c in counts.most_common(8) if c >= 2],
        "distinct": len(counts),
        "new_count": len(new),
        "new": new,
    }


def build_series(year_vs):
    by = defaultdict(list)
    for v in year_vs:
        s = v["cls"].get("series")
        if s:
            by[s].append(v)
    rows = [{"series": s, "parts": len(vs), "views": sum(v["views"] for v in vs),
             "span": [vs[0]["date"].isoformat(), vs[-1]["date"].isoformat()], "first": dd.ref(vs[0])}
            for s, vs in by.items() if len(vs) >= 2]
    rows.sort(key=lambda r: (-r["parts"], -r["views"]))
    return rows


def build_records(year_vs):
    stats = [v for v in year_vs if v["has_stats"] and v["views"] > 0]
    rec, used = [], set()

    def add(label, pool, key, value):
        pool = [v for v in pool if v["id"] not in used]
        if not pool:
            return
        v = max(pool, key=key)
        used.add(v["id"])
        rec.append(dd.ref(v, label=label, value=value(v)))

    # The most-watched video already has the spotlight.
    if stats:
        used.add(max(stats, key=lambda v: v["views"])["id"])
    add("Most liked", stats, lambda v: v["likes"], lambda v: "{:,} likes".format(v["likes"]))
    add("Most commented", stats, lambda v: v["comments"], lambda v: "{:,} comments".format(v["comments"]))
    add("Best loved", [v for v in stats if v["views"] >= 1000 and v["like_rate"] and is_content(v)],
        lambda v: v["like_rate"], lambda v: "{:.1f}% of viewers liked it".format(v["like_rate"] * 100))
    add("Most talked about", [v for v in stats if v["views"] >= 1000 and v["comment_rate"] and is_content(v)],
        lambda v: v["comment_rate"], lambda v: "a comment for every {:.0f} views".format(1 / v["comment_rate"]))
    add("Longest", stats, lambda v: v["duration"],
        lambda v: "{}h {:02d}m".format(v["duration"] // 3600, v["duration"] % 3600 // 60))
    add("Shortest", [v for v in stats if v["duration"] >= 60], lambda v: -v["duration"],
        lambda v: "{}m {:02d}s".format(v["duration"] // 60, v["duration"] % 60))
    return rec


def build_rhythm(year_vs, before_vs):
    def share(vs):
        c = Counter(v["date"].weekday() for v in vs)
        n = len(vs) or 1
        return [round(c[i] / n, 4) for i in range(7)], [c[i] for i in range(7)]
    this, counts = share(year_vs)
    before, _ = share(before_vs)
    return {"days": WEEKDAYS, "counts": counts, "share": this, "before": before}


def build_archive(index, queue, year, transcripts_dir):
    # imported_at for topics that predate this repo was backfilled to the
    # video's publish date, so it can't say how many topics existed on 1 Jan;
    # only stamps inside the year are used.
    posted = Counter()
    pre_year_last = None
    for v in index.get("videos", []):
        t = v.get("imported_at")
        if not t:
            continue
        if t[:4] == str(year):
            posted[int(t[5:7])] += 1
        if (v.get("published_at") or "")[:4] < str(year) and t[:4] == str(year):
            pre_year_last = max(pre_year_last or t, t)
    pending = sum(1 for v in index.get("videos", []) if v.get("status") == "pending")
    expeditions = sum(1 for s in queue.get("completed_series", [])
                      if (s.get("completed_date") or "").startswith(str(year)))
    transcripts = 0
    if os.path.isdir(transcripts_dir):
        transcripts = sum(1 for n in os.listdir(transcripts_dir) if n.endswith("_transcript.txt"))
    return {
        "posted": sum(posted.values()),
        "posted_by_month": [posted.get(m, 0) for m in range(1, 13)],
        "topics_now": sum(1 for v in index.get("videos", []) if v.get("discourse_topic_id")),
        "backlog_cleared": pre_year_last[:10] if pre_year_last and not pending else None,
        "pending": pending,
        "transcripts": transcripts,
        "expeditions": expeditions,
    }


def build(videos, today, year, transcripts, index, queue, transcripts_dir):
    year_vs = [v for v in videos if v["date"].year == year]
    prev_vs = [v for v in videos if v["date"].year == year - 1]
    before_vs = [v for v in videos if v["date"].year < year]
    spotlight = build_spotlight(videos, year_vs)
    top = build_top(year_vs)
    return {
        "year": year,
        "generated": today.isoformat(),
        "complete": today.year > year,
        "totals": build_totals(year_vs, prev_vs, transcripts),
        "channel_views": build_channel_views(videos, year),
        "spotlight": spotlight,
        "top": top,
        "breakouts": build_breakouts(year_vs, {spotlight["id"]} if spotlight else set()),
        "fast_starts": build_fast_starts(year_vs),
        "months": build_months(year_vs),
        "lanes": build_mix(year_vs, before_vs, LANE_GROUPS, lane_group),
        "formats": build_mix(year_vs, before_vs, FORMAT_GROUPS, format_group),
        "subjects": build_subjects(videos, year, year_vs),
        "series": build_series(year_vs),
        "records": build_records(year_vs),
        "rhythm": build_rhythm(year_vs, before_vs),
        "archive": build_archive(index, queue, year, transcripts_dir),
    }


def embed(html, data):
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    new, n = DATA_RE.subn(lambda m: m.group(1) + "const YEAR = " + payload + ";" + m.group(2), html)
    if n != 1:
        raise SystemExit("ERROR: year data markers not found in dashboard template")
    return new


def main():
    p = argparse.ArgumentParser(description="Build docs/year-in-review.html")
    p.add_argument("--year", type=int, help="calendar year to review (default: the stats' year in December, else the year before)")
    p.add_argument("--index", default="video_index.json")
    p.add_argument("--stats", default="youtube_stats.json")
    p.add_argument("--analytics", default="transcript_analytics.json")
    p.add_argument("--classification", default="video_classification.json")
    p.add_argument("--history-dir", default=stats_history.HISTORY_DIR)
    p.add_argument("--transcripts-dir", default="archive/transcripts")
    p.add_argument("--queue", default="series_queue.json")
    p.add_argument("--dashboard", default="docs/year-in-review.html")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    if not os.path.exists(args.stats):
        print("WARNING: {} not found — views and records will be empty".format(args.stats))
    videos, today = dd.load_videos(args.index, args.stats, args.analytics,
                                   args.classification, args.history_dir)
    # December reviews the year in progress; until then, the last full year
    # stays up, so 1 January doesn't swap the page for an empty new year.
    year = args.year or (today.year if today.month == 12 else today.year - 1)
    transcripts = load_transcripts(args.transcripts_dir)
    index = dd.load_json(args.index) or {}
    queue = dd.load_json(args.queue) or {}
    data = build(videos, today, year, transcripts, index, queue, args.transcripts_dir)

    t = data["totals"]["this"]
    print("Year in review {}: {} uploads, {:,} hours, {:,} views on them".format(
        year, t["uploads"], t["hours"], t["views"]))
    if data["spotlight"]:
        print("  video of the year: {} ({:,} views)".format(data["spotlight"]["title"], data["spotlight"]["views"]))
    print("  {} new subjects, {} forum topics posted, {} Keeper expeditions".format(
        data["subjects"]["new_count"], data["archive"]["posted"], data["archive"]["expeditions"]))

    with open(args.dashboard) as f:
        original = f.read()
    updated = embed(original, data)
    if updated == original:
        print("Year in review already up to date.")
        return
    if args.dry_run:
        print("DRY RUN — would update {}".format(args.dashboard))
        return
    with open(args.dashboard, "w") as f:
        f.write(updated)
    print("Year in review updated: {}".format(args.dashboard))


if __name__ == "__main__":
    sys.exit(main())
