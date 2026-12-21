#!/usr/bin/env python3
"""
Build docs/year-in-review.html — one calendar year of The Dungeon Dive.

Written for the forum community rather than as a stats report: what Daniel
ranked, loved and changed his mind about, what members did, and then the numbers.

The numbers are computed here on every run. The stories (Top 10 changes, forum
threads, debuts, small moments) are hand-written in year_review_notes.json, keyed
by year; a year without notes simply hides those sections. Quotes there are
verbatim from archive/transcripts/, and forum counts are a dated snapshot.

Same rules as the other dashboards: public data only, and videos are compared
by breakout ratio or by views at a fixed age, never by raw views alone — a
January upload has had eleven more months to collect views than a December one.

Inputs: video_index.json, youtube_stats.json, transcript_analytics.json,
video_classification.json, stats_history/, archive/transcripts/,
year_review_notes.json.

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
VIDEO_STEP, HOUR_STEP, VIEW_STEP = 500, 250, 1000000    # round numbers worth celebrating
LOVE_RE = re.compile(r"\bi love\b")
MIN_TRANSCRIPTS = 20    # a year needs this many before its phrase rate is compared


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
        "series": [{"date": d.isoformat(), "views": t} for d, t in zip(dates, totals)],
        "back_catalogue": {
            "gained": back_total,
            "videos": len(gains),
            "earning": sum(1 for g, _ in gains if g >= 1000),
            "top": [dd.ref(v, gained=g, lane=dd.lane_label(v["cls"].get("lane"))) for g, v in gains[:8]],
        },
    }


def build_celebration(videos, transcripts, year, channel_views, archive):
    """The whole channel's totals, and the round numbers it passed this year."""
    vs = [v for v in videos if v["date"].year <= year]
    marks = []
    hours = 0
    for n, v in enumerate(vs, 1):
        before, hours = hours, hours + v["duration"] / 3600
        if v["date"].year != year:
            continue
        if n % VIDEO_STEP == 0:
            marks.append({"date": v["date"].isoformat(), "what": "{:,} videos".format(n), "video": dd.ref(v)})
        if int(before // HOUR_STEP) != int(hours // HOUR_STEP):
            marks.append({"date": v["date"].isoformat(), "what": "{:,} hours of video".format(int(hours // HOUR_STEP) * HOUR_STEP),
                          "video": dd.ref(v)})
    # Totals are only complete on full-snapshot dates, about a week apart.
    series = channel_views["series"] if channel_views else []
    for a, b in zip(series, series[1:]):
        if a["views"] // VIEW_STEP != b["views"] // VIEW_STEP:
            marks.append({"date": b["date"], "by": True,
                          "what": "{} million views".format(b["views"] // VIEW_STEP * VIEW_STEP // 1000000)})
    if archive["backlog_cleared"]:
        marks.append({"date": archive["backlog_cleared"], "what": "The whole archive on the forum", "archive": True})
    marks.sort(key=lambda m: m["date"])
    return {
        "videos": len(vs),
        "since": vs[0]["date"].year,
        "hours": round(hours),
        "views": sum(v["views"] for v in vs),
        "words": sum(len(transcripts[v["id"]].split()) for v in vs if v["id"] in transcripts),
        "milestones": marks,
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


def build_subjects(year_vs):
    """Subjects with more than one video, grouped by franchise.

    A franchise whose videos all cover one game is shown under that game's name:
    readers know The Adventurer and Skyrim, not the line they belong to.
    """
    by = defaultdict(list)
    for v in year_vs:
        if subject_key(v):
            by[subject_key(v)].append(v)
    rows = []
    for key, vs in by.items():
        names = {v["cls"].get("subject") for v in vs}
        name = names.pop() if len(names) == 1 else key
        rows.append({"name": name or key, "count": len(vs)})
    rows.sort(key=lambda r: -r["count"])
    return {"top": [r for r in rows if r["count"] >= 2], "distinct": len(rows)}


def build_videogames(videos, year):
    counts = Counter(v["date"].year for v in videos if v["cls"].get("lane") == "videogame")
    first = min(v["date"].year for v in videos)
    return {"years": list(range(first, year + 1)),
            "counts": [counts[y] for y in range(first, year + 1)],
            "this": counts[year], "before": sum(n for y, n in counts.items() if y < year)}


def build_love(videos, transcripts, year):
    """How often Daniel says "I love", and whether this is his highest rate yet."""
    rates, out = {}, None
    by = defaultdict(list)
    for v in videos:
        if v["id"] in transcripts and v["date"].year <= year:
            by[v["date"].year].append(v)
    for y, vs in by.items():
        if len(vs) < MIN_TRANSCRIPTS:
            continue
        n = sum(len(LOVE_RE.findall(transcripts[v["id"]])) for v in vs)
        rates[y] = n / (sum(len(transcripts[v["id"]].split()) for v in vs) or 1)
        if y == year and n:
            out = {"count": n, "minutes": round(sum(v["duration"] for v in vs) / 60 / n, 1)}
    if out:
        out["record"] = len(rates) > 1 and rates[year] == max(rates.values())
    return out


def build_notes(notes, videos, year):
    """Resolve the hand-written notes' video ids to full references."""
    raw = notes.get(str(year))
    if not raw:
        return None
    by_id = {v["id"]: v for v in videos}

    def resolve(node):
        if isinstance(node, list):
            return [resolve(x) for x in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, val in node.items():
            if k in ("video", "source", "previous"):
                if val not in by_id:
                    raise SystemExit("ERROR: year_review_notes.json names unknown video {}".format(val))
                val = dd.ref(by_id[val])
            out[k] = resolve(val) if k not in ("video", "source", "previous") else val
        return out

    out = resolve(raw)
    for lst in (out.get("top_lists") or {}).get("lists", []):
        before = lst.pop("before")
        lst["dropped"] = [{"name": g, "was": i} for i, g in enumerate(before, 1) if g not in lst["now"]]
        lst["now"] = [{"name": g, "was": before.index(g) + 1 if g in before else None} for g in lst["now"]]
    return out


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


def relative_rate(videos, key):
    """{video id: its rate / the median rate of the uploads around it}.

    Like and comment rates drift over a year (the 2026 like rate more than halved
    from late August), so a raw rate would only find the best month. The ten
    uploads before and the ten after are taken separately and the higher median
    is used: next to a sudden drop, one pooled median flatters whatever sits on
    the edge.
    """
    pool = [v for v in videos if v[key] is not None and is_content(v)]
    half = dd.NEIGHBOURS // 2
    out = {}
    for i, v in enumerate(pool):
        sides = [pool[max(0, i - half):i], pool[i + 1:i + 1 + half]]
        base = max((dd.median([p[key] for p in side]) for side in sides if len(side) >= half // 2), default=None)
        if base:
            out[v["id"]] = v[key] / base
    return out


def build_records(videos, year_vs):
    stats = [v for v in year_vs if v["has_stats"] and v["views"] > 0]
    rec, used = [], set()

    def add(label, pool, key, value):
        pool = [v for v in pool if v["id"] not in used]
        if not pool:
            return
        v = max(pool, key=key)
        used.add(v["id"])
        rec.append(dd.ref(v, label=label, value=value(v)))

    # Outright maximums come first, so no video is ever passed over for them.
    add("Most liked", stats, lambda v: v["likes"], lambda v: "{:,} likes".format(v["likes"]))
    used.clear()
    add("Most commented", stats, lambda v: v["comments"], lambda v: "{:,} comments".format(v["comments"]))
    likes, comments = relative_rate(videos, "like_rate"), relative_rate(videos, "comment_rate")
    add("Best loved", [v for v in stats if v["views"] >= 1000 and v["id"] in likes],
        lambda v: likes[v["id"]], lambda v: "liked {:.1f}× as often as nearby uploads".format(likes[v["id"]]))
    add("Most talked about", [v for v in stats if v["views"] >= 1000 and v["id"] in comments],
        lambda v: comments[v["id"]], lambda v: "{:.1f}× the comment rate of nearby uploads".format(comments[v["id"]]))
    add("Longest", stats, lambda v: v["duration"],
        lambda v: "{}h {:02d}m".format(v["duration"] // 3600, v["duration"] % 3600 // 60))
    add("Shortest", [v for v in stats if v["duration"] >= 60], lambda v: -v["duration"],
        lambda v: "{}m {:02d}s".format(v["duration"] // 60, v["duration"] % 60))
    return rec


def build_archive(index, year, transcripts_dir):
    # imported_at for topics that predate this repo was backfilled to the
    # video's publish date, so it can't say how many topics existed on 1 Jan;
    # only stamps inside the year are used.
    posted = 0
    pre_year_last = None
    for v in index.get("videos", []):
        t = v.get("imported_at")
        if not t:
            continue
        if t[:4] == str(year):
            posted += 1
        if (v.get("published_at") or "")[:4] < str(year) and t[:4] == str(year):
            pre_year_last = max(pre_year_last or t, t)
    pending = sum(1 for v in index.get("videos", []) if v.get("status") == "pending")
    transcripts = 0
    if os.path.isdir(transcripts_dir):
        transcripts = sum(1 for n in os.listdir(transcripts_dir) if n.endswith("_transcript.txt"))
    return {
        "posted": posted,
        "topics_now": sum(1 for v in index.get("videos", []) if v.get("discourse_topic_id")),
        "backlog_cleared": pre_year_last[:10] if pre_year_last and not pending else None,
        "pending": pending,
        "transcripts": transcripts,
    }


def build(videos, today, year, transcripts, index, notes, transcripts_dir):
    year_vs = [v for v in videos if v["date"].year == year]
    prev_vs = [v for v in videos if v["date"].year == year - 1]
    before_vs = [v for v in videos if v["date"].year < year]
    channel_views = build_channel_views(videos, year)
    archive = build_archive(index, year, transcripts_dir)
    return {
        "year": year,
        "generated": today.isoformat(),
        "complete": today.year > year,
        "totals": build_totals(year_vs, prev_vs, transcripts),
        "channel_views": channel_views,
        "celebration": build_celebration(videos, transcripts, year, channel_views, archive),
        "spotlight": build_spotlight(videos, year_vs),
        "top": build_top(year_vs),
        "months": build_months(year_vs),
        "lanes": build_mix(year_vs, before_vs, LANE_GROUPS, lane_group),
        "formats": build_mix(year_vs, before_vs, FORMAT_GROUPS, format_group),
        "subjects": build_subjects(year_vs),
        "series": build_series(year_vs),
        "records": build_records(videos, year_vs),
        "videogames": build_videogames(videos, year),
        "love": build_love(videos, transcripts, year),
        "notes": build_notes(notes, videos, year),
        "archive": archive,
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
    p.add_argument("--notes", default="year_review_notes.json")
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
    notes = dd.load_json(args.notes) or {}
    data = build(videos, today, year, transcripts, index, notes, args.transcripts_dir)

    t = data["totals"]["this"]
    print("Year in review {}: {} uploads, {:,} hours, {:,} views on them".format(
        year, t["uploads"], t["hours"], t["views"]))
    if data["spotlight"]:
        print("  video of the year: {} ({:,} views)".format(data["spotlight"]["title"], data["spotlight"]["views"]))
    print("  {} forum topics posted, notes: {}".format(
        data["archive"]["posted"], "yes" if data["notes"] else "none for this year"))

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
