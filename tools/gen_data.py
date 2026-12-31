"""Deterministic dataset generator for problem 17043 (follow-feed fan-out).

    python3 tools/gen_data.py <dataset: dev|edge|hidden> <out_dir>

Writes spec/, graph/, posts/, requests/ into <out_dir>.  Nothing is random at
run time: every value comes from random.Random(seed).
"""
import csv
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.normpath(os.path.join(HERE, "..", "harbor_task", "tests", "fixtures"))
sys.path.insert(0, FIXTURES)
import reference  # noqa: E402

WORDS = ["峰会", "发布", "复盘", "路演", "新品", "招聘", "财报", "直播", "徒步", "咖啡",
         "开源", "版本", "事故", "容量", "压测", "缓存", "队列", "索引", "分片", "回放"]

PARAMS = {
    "dev": dict(seed=17043, n_users=90, n_celeb=6, n_posts=420, n_requests=36, n_files=3,
                chain=4, page_size=64, start="2026-01-01", end="2026-06-30",
                k_celeb=2, k_normal=6, celebrity_threshold=10, segment_max_entries=64,
                limits={"entries_scanned": 4000, "page_reads": 1200, "bytes_written": 400000,
                        "wall_clock_seconds": 5, "peak_rss_bytes": 134217728}),
    "hidden": dict(seed=99431, n_users=600, n_celeb=24, n_posts=4000, n_requests=1200, n_files=6,
                   chain=60, page_size=32, start="2026-01-01", end="2026-06-30",
                   k_celeb=4, k_normal=20, celebrity_threshold=50, segment_max_entries=128,
                   limits={"entries_scanned": 120000, "page_reads": 32000, "bytes_written": 6000000,
                           "wall_clock_seconds": 15, "peak_rss_bytes": 209715200}),
}


def _day(rng, start, end):
    y0, m0, d0 = map(int, start.split("-"))
    y1, m1, d1 = map(int, end.split("-"))
    import datetime as dt
    a = dt.date(y0, m0, d0).toordinal()
    b = dt.date(y1, m1, d1).toordinal()
    return dt.date.fromordinal(rng.randint(a, b))


def _ts(d, hh, mm, ss):
    return "%04d-%02d-%02dT%02d:%02d:%02d" % (d.year, d.month, d.day, hh, mm, ss)


def _write_csv(path, header, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def _write_jsonl(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for it in items:
            if isinstance(it, str):
                fh.write(it + "\n")
            else:
                fh.write(json.dumps(it, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")


def build_random(out_dir, p):
    rng = random.Random(p["seed"])
    users = []
    for i in range(1, p["n_users"] + 1):
        uid = "u%04d" % i
        status = "suspended" if i % 97 == 0 else "active"
        users.append({"user_id": uid, "handle": "@user_%04d" % i, "status": status,
                      "created_at": "2025-11-01T00:00:00"})
    ids = [u["user_id"] for u in users]
    celebs = ids[:p["n_celeb"]]
    normals = ids[p["n_celeb"]:]

    follows = []
    seen = set()
    k_celeb = p.get("k_celeb", 2)
    k_normal = p.get("k_normal", 6)
    for u in normals:
        for c in rng.sample(celebs, min(k_celeb, len(celebs))):
            if (u, c) not in seen:
                seen.add((u, c))
                fu = _ts(_day(rng, "2025-11-01", "2025-12-31"), 9, 0, 0)
                un = ""
                if rng.random() < 0.05:
                    un = _ts(_day(rng, "2026-04-01", "2026-06-15"), 9, 0, 0)
                follows.append((u, c, fu, un))
        pool = [x for x in normals if x != u]
        for t in rng.sample(pool, min(k_normal, len(pool))):
            if (u, t) in seen:
                continue
            seen.add((u, t))
            fu = _ts(_day(rng, "2025-11-01", "2026-02-28"), 9, 0, 0)
            un = ""
            if rng.random() < 0.12:
                un = _ts(_day(rng, "2026-03-01", "2026-06-15"), 9, 0, 0)
            follows.append((u, t, fu, un))
    for u in celebs:
        for t in rng.sample(normals, min(k_normal, len(normals))):
            if (u, t) in seen:
                continue
            seen.add((u, t))
            follows.append((u, t, _ts(_day(rng, "2025-11-01", "2026-02-28"), 9, 0, 0), ""))
    follows.sort(key=lambda r: (r[0], r[1], r[2]))

    # blocks / mutes are drawn from real follow edges (blocker follows the
    # blocked author) so the rule actually bites: a view of that author would
    # otherwise show up in the blocker's timeline.
    blocks, mutes = [], []
    edge_pool = [(u, c) for (u, c, _fu, un) in follows if c not in celebs and not un]
    edge_pool.sort()
    for (u, c) in rng.sample(edge_pool, min(len(edge_pool), max(1, p["n_users"] // 40))):
        blocks.append((u, c))
    for (u, c) in rng.sample(edge_pool, min(len(edge_pool), max(1, p["n_users"] // 25))):
        if (u, c) not in blocks:
            mutes.append((u, c))

    events = []
    eid = [0]

    def next_id():
        eid[0] += 1
        return "e%07d" % eid[0]

    posts = []
    for i in range(p["n_posts"]):
        pid = "p%07d" % (i + 1)
        author = rng.choice(celebs) if rng.random() < 0.6 else rng.choice(normals)
        d = _day(rng, p["start"], p["end"])
        ts = _ts(d, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
        vis = rng.choices(["public", "followers", "private"], weights=[85, 12, 3])[0]
        text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(3, 9)))
        posts.append({"post_id": pid, "author_id": author, "created_at": ts, "visibility": vis, "text": text})
        events.append((ts, next_id(), {"event_id": None, "event_time": ts, "event_type": "post_created",
                                       "post_id": pid, "author_id": author, "created_at": ts,
                                       "text": text, "visibility": vis}))
    for post in posts:
        if rng.random() < 0.15:
            for _ in range(rng.randint(1, 2)):
                d = _day(rng, post["created_at"][:10], p["end"])
                ts = _ts(d, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
                if ts <= post["created_at"]:
                    continue
                events.append((ts, next_id(), {"event_id": None, "event_time": ts, "event_type": "post_edited",
                                               "post_id": post["post_id"],
                                               "text": " ".join(rng.choice(WORDS) for _ in range(rng.randint(3, 9)))}))
        if rng.random() < 0.08:
            d = _day(rng, post["created_at"][:10], p["end"])
            ts = _ts(d, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
            if ts > post["created_at"]:
                events.append((ts, next_id(), {"event_id": None, "event_time": ts, "event_type": "post_deleted",
                                               "post_id": post["post_id"]}))
        if rng.random() < 0.06:
            d = _day(rng, post["created_at"][:10], p["end"])
            ts = _ts(d, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
            if ts > post["created_at"]:
                events.append((ts, next_id(), {"event_id": None, "event_time": ts, "event_type": "visibility_changed",
                                               "post_id": post["post_id"],
                                               "visibility": rng.choice(["public", "followers", "private"])}))
        for _ in range(rng.randint(0, 4)):
            d = _day(rng, post["created_at"][:10], p["end"])
            ts = _ts(d, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
            if ts <= post["created_at"]:
                continue
            events.append((ts, next_id(), {"event_id": None, "event_time": ts, "event_type": "reaction",
                                           "post_id": post["post_id"], "kind": rng.choice(["like", "like", "comment", "repost"]),
                                           "delta": -1 if rng.random() < 0.08 else 1}))
    events.sort(key=lambda e: (e[0], e[1]))
    lines = []
    for _ts_, e, ev in events:
        ev["event_id"] = e
        lines.append(ev)

    # a few deliberately broken rows so rejects.csv is exercised on every dataset
    n = len(lines)
    broken = [
        "{not json",
        json.dumps({"event_id": "bad-1", "event_time": "2026-02-30T10:00:00", "event_type": "post_created",
                    "post_id": "pX1", "author_id": ids[0], "created_at": "2026-02-01T10:00:00", "text": "x",
                    "visibility": "public"}, ensure_ascii=False),
        json.dumps({"event_id": "bad-2", "event_time": "2026-02-01T10:00:00", "event_type": "post_created",
                    "post_id": "pX2", "author_id": "u9999", "created_at": "2026-02-01T10:00:00", "text": "x",
                    "visibility": "public"}, ensure_ascii=False),
        json.dumps({"event_id": "bad-3", "event_time": "2026-02-01T10:00:00", "event_type": "post_edited",
                    "post_id": "pZZZ", "text": "y"}, ensure_ascii=False),
        json.dumps({"event_id": "bad-4", "event_time": "2026-02-01T10:00:00", "event_type": "reaction",
                    "post_id": lines[0]["post_id"], "kind": "poke", "delta": 1}, ensure_ascii=False),
        json.dumps({"event_id": "bad-5", "event_time": "2026-02-01T10:00:00", "event_type": "post_edited",
                    "post_id": lines[0]["post_id"], "text": "dup"}, ensure_ascii=False),
        json.dumps({"event_id": "bad-5", "event_time": "2026-02-01T10:00:00", "event_type": "post_edited",
                    "post_id": lines[0]["post_id"], "text": "dup again"}, ensure_ascii=False),
        json.dumps({"event_id": "", "event_time": "2026-02-01T10:00:00", "event_type": "post_edited",
                    "post_id": lines[0]["post_id"], "text": "no id"}, ensure_ascii=False),
    ]
    n_files = p["n_files"]
    chunks = [[] for _ in range(n_files)]
    per = (len(lines) + n_files - 1) // n_files
    for i, ln in enumerate(lines):
        chunks[min(i // per, n_files - 1)].append(ln)
    for b in broken:
        chunks[n_files - 1].append(b)

    requests = []
    for i in range(1, p["n_requests"] + 1):
        viewer = rng.choice(ids)
        as_of = _day(rng, "2026-02-01", "2026-07-15").isoformat()
        limit = rng.choice([5, 8, 10, 20, 20, 50, 200])
        requests.append({"request_id": "r%04d" % i, "viewer_id": viewer, "as_of": as_of,
                         "cursor": "", "limit": str(limit)})

    write(out_dir, p, users, follows, blocks, mutes, chunks, requests, seed_for_chains=p["seed"], n_chain=p["chain"])
    return requests


def write(out_dir, p, users, follows, blocks, mutes, chunks, requests, seed_for_chains, n_chain):
    for sub in ("spec", "graph", "posts", "requests"):
        os.makedirs(os.path.join(out_dir, sub), exist_ok=True)
    _write_csv(os.path.join(out_dir, "graph", "users.csv"),
               ["user_id", "handle", "status", "created_at"],
               [[u["user_id"], u["handle"], u["status"], u["created_at"]] for u in users])
    _write_csv(os.path.join(out_dir, "graph", "follows.csv"),
               ["follower_id", "followee_id", "followed_at", "unfollowed_at"], follows)
    _write_csv(os.path.join(out_dir, "graph", "blocks.csv"), ["blocker_id", "blocked_id"], blocks)
    _write_csv(os.path.join(out_dir, "graph", "mutes.csv"), ["muter_id", "muted_id"], mutes)
    for i, ch in enumerate(chunks):
        _write_jsonl(os.path.join(out_dir, "posts", "posts_%02d.jsonl" % i), ch)
    _write_csv(os.path.join(out_dir, "requests", "requests.csv"),
               ["request_id", "viewer_id", "as_of", "cursor", "limit"],
               [[r["request_id"], r["viewer_id"], r["as_of"], r["cursor"], r["limit"]] for r in requests])
    write_spec(out_dir, p)


def write_spec(out_dir, p):
    os.makedirs(os.path.join(out_dir, "spec"), exist_ok=True)
    fanout = {
        "version": 1,
        "page_size_entries": p["page_size"],
        "celebrity_follower_threshold": p.get("celebrity_threshold", 200),
        "segment_max_entries": p.get("segment_max_entries", 256),
        "default_limit": 20,
        "max_limit": 100,
    }
    with open(os.path.join(out_dir, "spec", "fanout.json"), "w", encoding="utf-8") as fh:
        json.dump(fanout, fh, ensure_ascii=False, sort_keys=True, indent=2)
        fh.write("\n")
    limits = p.get("limits") or {
        "entries_scanned": 0, "page_reads": 0, "bytes_written": 0,
        "wall_clock_seconds": 0, "peak_rss_bytes": 0,
    }
    with open(os.path.join(out_dir, "spec", "budgets.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "limits": limits}, fh, ensure_ascii=False, sort_keys=True, indent=2)
        fh.write("\n")


def add_chained_requests(out_dir, p, n_chain):
    """After the base requests exist, add follow-up requests that pass the
    next_cursor of an earlier request back in."""
    path = os.path.join(out_dir, "requests", "requests.csv")
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    result = reference.run_oracle(out_dir)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["request_id", "viewer_id", "as_of", "cursor", "limit"])
        for r in rows:
            w.writerow([r["request_id"], r["viewer_id"], r["as_of"], r["cursor"], r["limit"]])
        added = 0
        for r in rows:
            if added >= n_chain:
                break
            doc = result["timelines"].get(r["request_id"]) or {}
            nxt = doc.get("next_cursor")
            if not nxt:
                continue
            added += 1
            w.writerow(["r%04dc%d" % (int(r["request_id"][1:]), added), r["viewer_id"], r["as_of"], nxt, r["limit"]])
    return added


def build_edge(out_dir):
    """Hand-written minimum boundary case for every rule in the instruction."""
    p = dict(page_size=8, celebrity_threshold=4, segment_max_entries=16,
             limits={"entries_scanned": 400, "page_reads": 200, "bytes_written": 50000,
                     "wall_clock_seconds": 5, "peak_rss_bytes": 134217728})
    users = []
    for i in range(1, 13):
        uid = "u%04d" % i
        status = "suspended" if i == 12 else "active"
        users.append({"user_id": uid, "handle": "@e%02d" % i, "status": status, "created_at": "2025-11-01T00:00:00"})
    ids = [u["user_id"] for u in users]
    follows = []
    # u0001 is the celebrity (>= 4 followers), u0002..u0004 normal
    for f in ("u0005", "u0006", "u0007", "u0008", "u0009"):
        follows.append((f, "u0001", "2025-12-01T00:00:00", ""))
    for f in ("u0005", "u0006"):
        follows.append((f, "u0002", "2026-01-10T00:00:00", ""))     # followed after p0002 was posted
    follows.append(("u0007", "u0003", "2025-12-01T00:00:00", "2026-02-01T00:00:00"))  # unfollowed mid-way
    follows.append(("u0005", "u0004", "2025-12-01T00:00:00", ""))
    follows.append(("u0005", "u0002", "2025-12-05T00:00:00", "2026-03-01T00:00:00"))  # earlier follow, then unfollow
    blocks = [("u0008", "u0002")]
    mutes = [("u0009", "u0001")]

    ev = []

    def add(**kw):
        ev.append(kw)

    add(event_id="x001", event_time="2026-01-01T08:00:00", event_type="post_created", post_id="p0001",
        author_id="u0001", created_at="2026-01-01T08:00:00", text="celebrity first", visibility="public")
    add(event_id="x002", event_time="2026-01-05T08:00:00", event_type="post_created", post_id="p0002",
        author_id="u0002", created_at="2026-01-05T08:00:00", text="before u0005 follows", visibility="public")
    add(event_id="x003", event_time="2026-01-15T08:00:00", event_type="post_created", post_id="p0003",
        author_id="u0002", created_at="2026-01-15T08:00:00", text="after u0005 follows", visibility="followers")
    add(event_id="x004", event_time="2026-01-20T08:00:00", event_type="post_created", post_id="p0004",
        author_id="u0003", created_at="2026-01-20T08:00:00", text="before unfollow", visibility="public")
    add(event_id="x005", event_time="2026-02-05T08:00:00", event_type="post_created", post_id="p0005",
        author_id="u0003", created_at="2026-02-05T08:00:00", text="after unfollow", visibility="public")
    add(event_id="x006", event_time="2026-02-10T08:00:00", event_type="post_created", post_id="p0006",
        author_id="u0004", created_at="2026-02-10T08:00:00", text="blocked author", visibility="public")
    add(event_id="x007", event_time="2026-02-11T08:00:00", event_type="post_created", post_id="p0007",
        author_id="u0002", created_at="2026-02-11T08:00:00", text="muted author", visibility="public")
    add(event_id="x008", event_time="2026-02-12T08:00:00", event_type="post_created", post_id="p0008",
        author_id="u0004", created_at="2026-02-12T08:00:00", text="private post", visibility="private")
    add(event_id="x009", event_time="2026-02-13T08:00:00", event_type="post_created", post_id="p0009",
        author_id="u0012", created_at="2026-02-13T08:00:00", text="suspended author", visibility="public")
    add(event_id="x010", event_time="2026-02-14T08:00:00", event_type="post_created", post_id="p0010",
        author_id="u0001", created_at="2026-02-14T08:00:00", text="edited later", visibility="public")
    add(event_id="x011", event_time="2026-02-20T08:00:00", event_type="post_edited", post_id="p0010",
        text="edited once")
    add(event_id="x012", event_time="2026-03-01T08:00:00", event_type="post_edited", post_id="p0010",
        text="edited twice")
    add(event_id="x013", event_time="2026-02-16T08:00:00", event_type="post_created", post_id="p0011",
        author_id="u0001", created_at="2026-02-16T08:00:00", text="deleted later", visibility="public")
    add(event_id="x014", event_time="2026-03-02T08:00:00", event_type="post_deleted", post_id="p0011")
    add(event_id="x015", event_time="2026-02-17T08:00:00", event_type="post_created", post_id="p0012",
        author_id="u0001", created_at="2026-02-17T08:00:00", text="turns private", visibility="public")
    add(event_id="x016", event_time="2026-03-03T08:00:00", event_type="visibility_changed", post_id="p0012",
        visibility="private")
    add(event_id="x017", event_time="2026-02-18T08:00:00", event_type="post_created", post_id="p0013",
        author_id="u0001", created_at="2026-02-18T08:00:00", text="same second A", visibility="public")
    add(event_id="x018", event_time="2026-02-18T08:00:00", event_type="post_created", post_id="p0014",
        author_id="u0001", created_at="2026-02-18T08:00:00", text="same second B", visibility="public")
    add(event_id="x019", event_time="2026-02-19T09:00:00", event_type="reaction", post_id="p0001", kind="like", delta=3)
    add(event_id="x020", event_time="2026-02-19T09:00:01", event_type="reaction", post_id="p0001", kind="like", delta=-1)
    add(event_id="x021", event_time="2026-02-19T09:00:02", event_type="reaction", post_id="p0001", kind="comment", delta=2)
    add(event_id="x022", event_time="2026-02-19T09:00:03", event_type="reaction", post_id="p0001", kind="repost", delta=-5)
    add(event_id="x023", event_time="2026-02-19T09:00:04", event_type="reaction", post_id="p0001", kind="like", delta=1)
    # boundary: event at 23:59:59 on as_of day still counts, 00:00:00 next day does not
    add(event_id="x024", event_time="2026-02-25T23:59:59", event_type="reaction", post_id="p0001", kind="like", delta=1)
    add(event_id="x025", event_time="2026-02-26T00:00:00", event_type="reaction", post_id="p0001", kind="like", delta=1)
    # rejects
    add(event_id="x026", event_time="2026-02-27T08:00:00", event_type="post_created", post_id="p0020",
        author_id="u0005", created_at="2026-02-27T08:00:00", text="dup post id", visibility="public")
    add(event_id="x027", event_time="2026-02-28T08:00:00", event_type="post_created", post_id="p0020",
        author_id="u0005", created_at="2026-02-28T08:00:00", text="dup post id", visibility="public")
    add(event_id="x028", event_time="2026-02-28T09:00:00", event_type="post_edited", post_id="p9999", text="ghost")
    add(event_id="x029", event_time="2026-02-28T09:00:01", event_type="reaction", post_id="p0001", kind="like", delta="1")
    add(event_id="x030", event_time="2026-02-28T09:00:02", event_type="visibility_changed", post_id="p0001",
        visibility="secret")
    add(event_id="x031", event_time="2026-02-28T09:00:03", event_type="weird_event", post_id="p0001")
    add(event_id="x032", event_time="not-a-time", event_type="post_created", post_id="p0021", author_id="u0005",
        created_at="2026-02-28T08:00:00", text="bad time", visibility="public")
    add(event_id="x033", event_time="2026-02-28T09:00:04", event_type="post_created", post_id="p0022",
        author_id="u0005", created_at="2026-02-30T08:00:00", text="bad created", visibility="public")
    add(event_id="x034", event_time="2026-02-28T09:00:05", event_type="post_created", post_id="p0023",
        author_id="u0005", created_at="2026-02-28T08:00:00", text="bad visibility", visibility="friends")
    add(event_id="x035", event_time="2026-02-28T09:00:06", event_type="post_created", post_id="p0024",
        author_id="u9999", created_at="2026-02-28T08:00:00", text="ghost author", visibility="public")
    add(event_id="x036", event_time="2026-02-28T09:00:07", event_type="post_edited", post_id="p0020")
    add(event_id="x001", event_time="2026-02-28T09:00:08", event_type="post_edited", post_id="p0020", text="dup event id")
    add(event_id="x037", event_time="2026-02-28T09:00:09", event_type="post_created", post_id="p0025",
        author_id="u0005", created_at="2026-02-28T08:00:00", text="empty id guard", visibility="public")
    # boundary: created_at exactly at the cutoff instant of as_of=2026-02-25
    add(event_id="x038", event_time="2026-02-26T00:00:00", event_type="post_created", post_id="p0026",
        author_id="u0001", created_at="2026-02-26T00:00:00", text="exactly at cutoff", visibility="public")
    ev.append("not json at all")
    ev.append(json.dumps([1, 2, 3]))
    ev.append(json.dumps({"event_time": "2026-02-28T09:00:10", "event_type": "post_edited", "post_id": "p0001",
                          "text": "no event id"}, ensure_ascii=False))

    chunks = [ev[: len(ev) // 2], ev[len(ev) // 2:]]
    requests = [
        {"request_id": "q01", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "", "limit": "20"},
        {"request_id": "q02", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "", "limit": "3"},
        {"request_id": "q03", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "", "limit": "3"},
        {"request_id": "q04", "viewer_id": "u0008", "as_of": "2026-02-25", "cursor": "", "limit": "20"},
        {"request_id": "q05", "viewer_id": "u0009", "as_of": "2026-02-25", "cursor": "", "limit": "20"},
        {"request_id": "q06", "viewer_id": "u0005", "as_of": "2026-03-05", "cursor": "", "limit": "20"},
        {"request_id": "q07", "viewer_id": "u0007", "as_of": "2026-01-25", "cursor": "", "limit": "20"},
        {"request_id": "q08", "viewer_id": "u0007", "as_of": "2026-02-10", "cursor": "", "limit": "20"},
        {"request_id": "q09", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "v1:2026-01-01T08:00:00|p0001", "limit": "5"},
        {"request_id": "q10", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "garbage", "limit": "5"},
        {"request_id": "q11", "viewer_id": "u0005", "as_of": "2026-02-30", "cursor": "", "limit": "5"},
        {"request_id": "q12", "viewer_id": "u9999", "as_of": "2026-02-25", "cursor": "", "limit": "5"},
        {"request_id": "q13", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "", "limit": "0"},
        {"request_id": "q14", "viewer_id": "u0005", "as_of": "2026-02-25", "cursor": "", "limit": "500"},
        {"request_id": "q15", "viewer_id": "u0001", "as_of": "2026-02-25", "cursor": "", "limit": "20"},
        {"request_id": "q16", "viewer_id": "u0006", "as_of": "2026-01-12", "cursor": "", "limit": "20"},
    ]
    write(out_dir, p, users, follows, blocks, mutes, chunks, requests, seed_for_chains=0, n_chain=0)
    # q03 gets the real next_cursor of q02; q02 and q03 are the same page request otherwise
    res = reference.run_oracle(out_dir)
    nxt = res["timelines"]["q02"]["next_cursor"]
    for r in requests:
        if r["request_id"] == "q03":
            r["cursor"] = nxt or ""
    _write_csv(os.path.join(out_dir, "requests", "requests.csv"),
               ["request_id", "viewer_id", "as_of", "cursor", "limit"],
               [[r["request_id"], r["viewer_id"], r["as_of"], r["cursor"], r["limit"]] for r in requests])


def main(argv):
    if len(argv) != 3:
        print("usage: gen_data.py <dev|edge|hidden> <out_dir>")
        return 2
    name, out_dir = argv[1], argv[2]
    if name == "edge":
        build_edge(out_dir)
    else:
        p = PARAMS[name]
        os.makedirs(out_dir, exist_ok=True)
        build_random(out_dir, p)
        n = add_chained_requests(out_dir, p, p["chain"])
        print("%s: chained requests added = %d" % (name, n))
    print("wrote", out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
