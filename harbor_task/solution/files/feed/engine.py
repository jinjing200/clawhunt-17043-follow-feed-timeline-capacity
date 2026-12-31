"""Phases of the reference pipeline: plan -> fanout -> serve -> report."""
import bisect
import heapq
import json
import os
import time

from .spec import (REJECT_COLUMNS, date_ok, dt_ok, fingerprint, ingest, load_follows, load_pairs,
                   load_requests, load_spec, load_users, next_day)
from .storage import Store

CURSOR_PREFIX = "v1:"


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def make_cursor(entry):
    return "%s%s|%s" % (CURSOR_PREFIX, entry["created_at"], entry["post_id"])


def parse_cursor(cursor):
    if not isinstance(cursor, str) or not cursor.startswith(CURSOR_PREFIX):
        return None
    body = cursor[len(CURSOR_PREFIX):]
    if "|" not in body:
        return None
    ts, pid = body.split("|", 1)
    if not dt_ok(ts) or not pid:
        return None
    return (ts, pid)


# ------------------------------------------------------------------ phase 2
def build_store(posts, follows, blocks, mutes, sp, store):
    """Write one author log per author and push inbox segments for the
    authors below the celebrity threshold."""
    counts = {}
    for f in follows:
        if not f["unfollowed_at"]:
            counts[f["followee_id"]] = counts.get(f["followee_id"], 0) + 1
    celebrity = set(a for a, c in counts.items() if c >= sp["celebrity_threshold"])

    by_author = {}
    for p in posts.values():
        by_author.setdefault(p["author_id"], []).append(p)

    keys = {}
    author_seg = {}
    for author in sorted(by_author):
        plist = sorted(by_author[author], key=lambda p: (p["created_at"], p["post_id"]))
        name = "logs/%s.jsonl" % author
        entries = [{"post_id": p["post_id"], "author_id": author, "created_at": p["created_at"]} for p in plist]
        store.write_segment(name, entries)
        keys[name] = [(e["created_at"], e["post_id"]) for e in entries]
        author_seg[author] = name

    # follow windows grouped per followee, then per follower
    by_followee = {}
    for f in follows:
        if f["follower_id"] == f["followee_id"]:
            continue
        by_followee.setdefault(f["followee_id"], {}).setdefault(f["follower_id"], []).append(
            (f["followed_at"], f["unfollowed_at"]))
    windows = {}
    for followee, fans in by_followee.items():
        for follower, wins in fans.items():
            windows[(follower, followee)] = wins

    inbox = {}
    for author in sorted(by_author):
        if author in celebrity:
            continue
        for v, wins in sorted(by_followee.get(author, {}).items()):
            if (v, author) in blocks or (author, v) in blocks or (v, author) in mutes:
                continue
            for p in by_author[author]:
                c = p["created_at"]
                if any(fu <= c and (not un or c < un) for fu, un in wins):
                    inbox.setdefault(v, []).append(
                        {"post_id": p["post_id"], "author_id": author, "created_at": c})

    max_entries = max(1, sp["segment_max_entries"])
    for v in sorted(inbox):
        entries = sorted(inbox[v], key=lambda e: (e["created_at"], e["post_id"]))
        for i in range(0, len(entries), max_entries):
            chunk = entries[i:i + max_entries]
            name = "inbox/%s/seg-%04d.jsonl" % (v, i // max_entries + 1)
            store.write_segment(name, chunk)
            keys[name] = [(e["created_at"], e["post_id"]) for e in chunk]
    return keys, celebrity, author_seg, windows


# ------------------------------------------------------------------ phase 3
def _state_at(p, cutoff):
    text = p["text"]
    vis = p["visibility"]
    deleted = False
    react = {"like": 0, "comment": 0, "repost": 0}
    for (t, _seq, etype, payload) in p["changes"]:
        if t >= cutoff:
            break
        if etype == "post_edited":
            text = payload
        elif etype == "post_deleted":
            deleted = True
        elif etype == "visibility_changed":
            vis = payload
        elif etype == "reaction":
            kind, delta = payload
            react[kind] += delta
    for k in react:
        if react[k] < 0:
            react[k] = 0
    return text, vis, deleted, react


class _Head(object):
    """Max-heap item: newest (created_at, post_id) first."""
    __slots__ = ("key", "entry", "src")

    def __init__(self, key, entry, src):
        self.key = key
        self.entry = entry
        self.src = src

    def __lt__(self, other):
        return self.key > other.key


class _Source(object):
    """Backward reader over one segment: newest entry below the cursor first.

    Reads a small chunk at a time so the store only charges for the entries
    the merge actually consumes (plus at most one partial chunk per source).
    """
    __slots__ = ("name", "keys", "pos", "buf", "store", "chunk")

    def __init__(self, name, keys, hi, store, chunk):
        self.name = name
        self.keys = keys
        self.pos = hi
        self.buf = []
        self.store = store
        self.chunk = chunk

    def pop(self):
        if not self.buf:
            if self.pos <= 0:
                return None
            start = max(0, self.pos - self.chunk)
            got = list(self.store.read_segment(self.name, start, self.pos - start))
            self.buf = got[::-1]
            self.pos = start
        if not self.buf:
            return None
        return self.buf.pop(0)


def serve(req, ctx):
    sp = ctx["spec"]
    users = ctx["users"]
    posts = ctx["posts"]
    store = ctx["store"]
    rid = (req.get("request_id") or "").strip()
    viewer = (req.get("viewer_id") or "").strip()
    as_of = ctx["as_of_override"] or (req.get("as_of") or "").strip()
    cursor = (req.get("cursor") or "").strip()
    limit_raw = (req.get("limit") or "").strip()
    doc = {"request_id": rid, "viewer_id": viewer, "as_of": as_of}

    def fail(code):
        doc["error"] = code
        doc["entries"] = []
        doc["next_cursor"] = None
        return doc

    if not date_ok(as_of):
        return fail("invalid_date")
    if viewer not in users:
        return fail("unknown_viewer")
    try:
        limit = int(limit_raw) if limit_raw else sp["default_limit"]
    except ValueError:
        limit = 0
    if limit <= 0:
        return fail("invalid_limit")
    limit = min(limit, sp["max_limit"])
    key = None
    if cursor:
        key = parse_cursor(cursor)
        if key is None:
            return fail("invalid_cursor")

    cutoff = next_day(as_of)
    chunk = max(2, min(4, sp["page_size_entries"]))
    heap = []
    srcs = []
    for name, src_keys in ctx["sources"].get(viewer, []):
        # seek straight to the as_of boundary: entries created at or after the
        # cutoff can never be visible, so never read them
        hi = bisect.bisect_left(src_keys, (cutoff,))
        if key is not None:
            hi = min(hi, bisect.bisect_left(src_keys, key))
        if hi <= 0:
            continue
        src = _Source(name, src_keys, hi, store, chunk)
        srcs.append(src)
        e = src.pop()
        if e is not None:
            heapq.heappush(heap, _Head((e["created_at"], e["post_id"]), e, src))

    out = []
    while heap and len(out) <= limit:
        head = heapq.heappop(heap)
        nxt = head.src.pop()
        if nxt is not None:
            heapq.heappush(heap, _Head((nxt["created_at"], nxt["post_id"]), nxt, head.src))
        p = posts.get(head.entry["post_id"])
        if p is None:
            continue
        author = p["author_id"]
        if users.get(author, {}).get("status", "active") != "active":
            continue
        if p["created_at"] >= cutoff:
            continue
        text, svis, deleted, react = _state_at(p, cutoff)
        if deleted or svis == "private":
            continue
        if author != viewer and not ctx["follow_ok"](viewer, author, p["created_at"]):
            continue
        out.append({
            "post_id": p["post_id"], "author_id": author,
            "author_handle": users.get(author, {}).get("handle", ""),
            "created_at": p["created_at"], "text": text, "visibility": svis,
            "reactions": react,
        })
    page = out[:limit]
    doc["entries"] = page
    doc["next_cursor"] = make_cursor(page[-1]) if len(out) > limit and page else None
    return doc


# ------------------------------------------------------------------ driver
def run(input_dir, out_dir, as_of=None, resume=False, crash_after=None):
    t0 = time.time()
    sp = load_spec(input_dir)
    users = load_users(input_dir)
    follows = load_follows(input_dir)
    blocks = load_pairs(input_dir, "blocks.csv")
    mutes = load_pairs(input_dir, "mutes.csv")
    reqs = load_requests(input_dir)
    fp = fingerprint(input_dir, reqs)

    os.makedirs(out_dir, exist_ok=True)
    state_path = os.path.join(out_dir, "state.json")
    metrics_path = os.path.join(out_dir, "metrics.json")
    tl_dir = os.path.join(out_dir, "timelines")
    os.makedirs(tl_dir, exist_ok=True)

    if resume and os.path.exists(state_path):
        try:
            st = json.load(open(state_path, encoding="utf-8"))
        except ValueError:
            st = {}
        if st.get("complete") and st.get("fingerprint") == fp and st.get("as_of") == as_of:
            missing = [r for r in reqs
                       if not os.path.exists(os.path.join(tl_dir, "%s.json" % (r.get("request_id") or "").strip()))]
            if not missing:
                with open(metrics_path, "w", encoding="utf-8") as fh:
                    fh.write(_dumps(st["metrics"]))
                return 0

    store = Store(os.path.join(out_dir, "store"), page_size_entries=sp["page_size_entries"])
    posts, rejects = ingest(input_dir, users)
    t_ingest = time.time()

    keys, celebrity, author_seg, windows = build_store(posts, follows, blocks, mutes, sp, store)
    t_build = time.time()

    def follow_ok(viewer, author, created):
        for fu, un in windows.get((viewer, author), ()):
            if fu <= created and (not un or created < un):
                return True
        return False

    inbox_segs = {}
    for name in store.list_segments("inbox/"):
        inbox_segs.setdefault(name.split("/")[1], []).append(name)
    sources = {}
    for v in users:
        src = [(n, keys[n]) for n in inbox_segs.get(v, [])]
        for (follower, followee) in windows:
            if follower != v or followee not in celebrity:
                continue
            if (v, followee) in blocks or (followee, v) in blocks or (v, followee) in mutes:
                continue
            if followee in author_seg and all(n != author_seg[followee] for n, _k in src):
                src.append((author_seg[followee], keys[author_seg[followee]]))
        if v in author_seg:
            src.append((author_seg[v], keys[author_seg[v]]))
        sources[v] = src

    ctx = {"spec": sp, "users": users, "posts": posts, "store": store,
           "sources": sources, "follow_ok": follow_ok, "as_of_override": as_of}

    served = 0
    done = 0
    for req in reqs:
        doc = serve(req, ctx)
        with open(os.path.join(tl_dir, "%s.json" % doc["request_id"]), "w", encoding="utf-8") as fh:
            fh.write(_dumps(doc))
        served += len(doc.get("entries") or [])
        done += 1
        if crash_after is not None and done >= crash_after:
            # Simulated hard crash for the FEED_CRASH_AFTER fault-injection
            # hook: no completion marker, no metrics, no flush of anything the
            # process still holds in memory.
            os._exit(137)

    with open(os.path.join(out_dir, "rejects.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(REJECT_COLUMNS) + "\n")
        for row in rejects:
            fh.write(",".join(_csv_cell(c) for c in row) + "\n")

    t_serve = time.time()
    metrics = {
        "task": "17043",
        "store": store.stats(),
        "requests": len(reqs),
        "entries_served": served,
        "rejects": len(rejects),
        "celebrity_authors": len(celebrity),
        "phase_seconds": {"ingest": round(t_ingest - t0, 3), "build": round(t_build - t_ingest, 3),
                          "serve": round(t_serve - t_build, 3)},
        "total_seconds": round(t_serve - t0, 3),
        "limits": sp["limits"],
        "complete": True,
    }
    with open(metrics_path, "w", encoding="utf-8") as fh:
        fh.write(_dumps(metrics))
    with open(state_path, "w", encoding="utf-8") as fh:
        fh.write(_dumps({"version": 1, "complete": True, "fingerprint": fp, "as_of": as_of,
                         "requests_done": len(reqs), "metrics": metrics}))
    return 0


def _csv_cell(v):
    v = "" if v is None else str(v)
    if any(ch in v for ch in ',"\n\r'):
        return '"' + v.replace('"', '""') + '"'
    return v
