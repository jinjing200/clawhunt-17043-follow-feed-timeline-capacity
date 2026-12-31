"""Slow but obviously-correct oracle for problem 17043 (follow-feed fan-out).

Reads the whole input into memory and answers every request by brute force.
It is the authority for what a timeline must contain; the fast reference
solution in solution/files/feed must match it byte for byte (cursor values
included, because the cursor format is part of the task contract).

    run_oracle(input_dir) -> {"timelines": {request_id: doc}, "rejects": [row...],
                              "reject_rows": [...csv rows...]}
"""
import csv
import datetime as _dt
import json
import os

EVENT_TYPES = ("post_created", "post_edited", "post_deleted", "visibility_changed", "reaction")
VISIBILITIES = ("public", "followers", "private")
REACTION_KINDS = ("like", "comment", "repost")
REJECT_COLUMNS = ["source_file", "row_no", "event_id", "event_type", "reason_code", "detail"]
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
CURSOR_PREFIX = "v1:"


def _dt_ok(s):
    if not isinstance(s, str) or len(s) != 19 or s[4] != "-" or s[7] != "-" or s[10] != "T" \
            or s[13] != ":" or s[16] != ":":
        return False
    try:
        _dt.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]), int(s[17:19]))
    except ValueError:
        return False
    return True


def _date_ok(s):
    if not isinstance(s, str) or len(s) != 10 or s[4] != "-" or s[7] != "-":
        return False
    try:
        _dt.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except ValueError:
        return False
    return True


def _next_day(day):
    d = _dt.date(int(day[0:4]), int(day[5:7]), int(day[8:10])) + _dt.timedelta(days=1)
    return "%04d-%02d-%02dT00:00:00" % (d.year, d.month, d.day)


def _s(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return ""


def load_users(input_dir):
    users = {}
    with open(os.path.join(input_dir, "graph", "users.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            users[row["user_id"].strip()] = {
                "user_id": row["user_id"].strip(),
                "handle": row["handle"].strip(),
                "status": (row.get("status") or "active").strip() or "active",
            }
    return users


def load_follows(input_dir):
    follows = []
    with open(os.path.join(input_dir, "graph", "follows.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            follows.append({
                "follower_id": row["follower_id"].strip(),
                "followee_id": row["followee_id"].strip(),
                "followed_at": row["followed_at"].strip(),
                "unfollowed_at": (row.get("unfollowed_at") or "").strip(),
            })
    return follows


def load_pairs(input_dir, name):
    path = os.path.join(input_dir, "graph", name)
    out = set()
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            a = (row.get("blocker_id") or row.get("muter_id") or "").strip()
            b = (row.get("blocked_id") or row.get("muted_id") or "").strip()
            out.add((a, b))
    return out


def post_files(input_dir):
    root = os.path.join(input_dir, "posts")
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(".jsonl"):
                rel = os.path.relpath(os.path.join(dirpath, f), input_dir).replace(os.sep, "/")
                found.append(rel)
    return sorted(found)


def ingest(input_dir, users):
    """Returns (posts, rejects). posts: list of accepted events in ingest order."""
    rejects = []
    seen_ids = set()
    posts = {}          # post_id -> record
    events = []

    def reject(src, row_no, ev, code, detail):
        rejects.append({
            "source_file": src,
            "row_no": str(row_no),
            "event_id": _s(ev.get("event_id")) if isinstance(ev, dict) else "",
            "event_type": _s(ev.get("event_type")) if isinstance(ev, dict) else "",
            "reason_code": code,
            "detail": detail,
        })

    for rel in post_files(input_dir):
        path = os.path.join(input_dir, rel)
        with open(path, "r", encoding="utf-8") as fh:
            row_no = 0
            for raw in fh:
                if not raw.strip():
                    continue
                row_no += 1
                try:
                    ev = json.loads(raw)
                except ValueError:
                    reject(rel, row_no, None, "malformed_record", "json")
                    continue
                if not isinstance(ev, dict):
                    reject(rel, row_no, None, "malformed_record", "json_not_object")
                    continue
                eid = _s(ev.get("event_id")).strip()
                if not eid:
                    reject(rel, row_no, ev, "missing_field", "event_id")
                    continue
                if eid in seen_ids:
                    reject(rel, row_no, ev, "duplicate_event_id", eid)
                    continue
                seen_ids.add(eid)
                etime = _s(ev.get("event_time")).strip()
                etype = _s(ev.get("event_type")).strip()
                pid = _s(ev.get("post_id")).strip()
                if not etime:
                    reject(rel, row_no, ev, "missing_field", "event_time")
                    continue
                if not etype:
                    reject(rel, row_no, ev, "missing_field", "event_type")
                    continue
                if not pid:
                    reject(rel, row_no, ev, "missing_field", "post_id")
                    continue
                if not _dt_ok(etime):
                    reject(rel, row_no, ev, "invalid_datetime", "event_time")
                    continue
                if etype not in EVENT_TYPES:
                    reject(rel, row_no, ev, "unknown_event_type", etype)
                    continue

                if etype == "post_created":
                    author = _s(ev.get("author_id")).strip()
                    created = _s(ev.get("created_at")).strip()
                    vis = _s(ev.get("visibility")).strip()
                    if not author:
                        reject(rel, row_no, ev, "missing_field", "author_id")
                        continue
                    if "text" not in ev or ev.get("text") is None or not isinstance(ev.get("text"), str):
                        reject(rel, row_no, ev, "missing_field", "text")
                        continue
                    if not created:
                        reject(rel, row_no, ev, "missing_field", "created_at")
                        continue
                    if not _dt_ok(created):
                        reject(rel, row_no, ev, "invalid_datetime", "created_at")
                        continue
                    if not vis:
                        reject(rel, row_no, ev, "missing_field", "visibility")
                        continue
                    if vis not in VISIBILITIES:
                        reject(rel, row_no, ev, "unknown_visibility", vis)
                        continue
                    if author not in users:
                        reject(rel, row_no, ev, "unknown_user", author)
                        continue
                    if pid in posts:
                        reject(rel, row_no, ev, "duplicate_post_id", pid)
                        continue
                    posts[pid] = {
                        "post_id": pid, "author_id": author, "created_at": created,
                        "text": ev.get("text"), "visibility": vis, "seq": len(events),
                    }
                    events.append(("post_created", etime, eid, pid, ev))
                    continue

                if pid not in posts:
                    reject(rel, row_no, ev, "unknown_post", pid)
                    continue

                if etype == "post_edited":
                    if "text" not in ev or ev.get("text") is None or not isinstance(ev.get("text"), str):
                        reject(rel, row_no, ev, "missing_field", "text")
                        continue
                elif etype == "visibility_changed":
                    vis = _s(ev.get("visibility")).strip()
                    if not vis:
                        reject(rel, row_no, ev, "missing_field", "visibility")
                        continue
                    if vis not in VISIBILITIES:
                        reject(rel, row_no, ev, "unknown_visibility", vis)
                        continue
                elif etype == "reaction":
                    kind = _s(ev.get("kind")).strip()
                    if kind not in REACTION_KINDS:
                        reject(rel, row_no, ev, "unknown_reaction_kind", kind)
                        continue
                    delta = ev.get("delta", 1)
                    if isinstance(delta, bool) or not isinstance(delta, int):
                        reject(rel, row_no, ev, "invalid_delta", _s(delta))
                        continue
                events.append((etype, etime, eid, pid, ev))

    # global acceptance order: every accepted event gets a running number
    numbered = [(i, e) for i, e in enumerate(events)]
    return numbered, posts, rejects


def _sorted_events(posts, events):
    return sorted([e for e in events], key=lambda e: (e[1][1], e[0]))


def _state_as_of(posts, ordered, cutoff):
    """Apply every event with event_time < cutoff, in (event_time, accept seq) order."""
    state = {}
    for pid, p in posts.items():
        state[pid] = {"text": p["text"], "visibility": p["visibility"], "deleted": False,
                      "reactions": {"like": 0, "comment": 0, "repost": 0}}
    for _seq, (etype, etime, eid, pid, ev) in ordered:
        if etime >= cutoff:
            break
        st = state[pid]
        if etype == "post_edited":
            st["text"] = ev.get("text")
        elif etype == "post_deleted":
            st["deleted"] = True
        elif etype == "visibility_changed":
            st["visibility"] = _s(ev.get("visibility")).strip()
        elif etype == "reaction":
            st["reactions"][_s(ev.get("kind")).strip()] += ev.get("delta", 1)
    for st in state.values():
        for k in st["reactions"]:
            if st["reactions"][k] < 0:
                st["reactions"][k] = 0
    return state


def visible_entries(input_dir, users, follows, blocks, mutes, posts, events, viewer, as_of, state=None):
    cutoff = _next_day(as_of)
    if state is None:
        state = _state_as_of(posts, _sorted_events(posts, events), cutoff)
    out = []
    mine = {}
    for f in follows:
        if f["follower_id"] == viewer and f["followed_at"] < cutoff:
            mine.setdefault(f["followee_id"], []).append((f["followed_at"], f["unfollowed_at"]))
    for pid, p in posts.items():
        st = state[pid]
        if st["deleted"] or st["visibility"] == "private":
            continue
        author = p["author_id"]
        if users.get(author, {}).get("status", "active") != "active":
            continue
        if (viewer, author) in blocks or (author, viewer) in blocks:
            continue
        if (viewer, author) in mutes:
            continue
        if p["created_at"] >= cutoff:
            continue
        if author != viewer:
            ok = False
            for fu, un in mine.get(author, ()):
                if fu <= p["created_at"] and (not un or p["created_at"] < un):
                    ok = True
                    break
            if not ok:
                continue
        out.append({
            "post_id": pid,
            "author_id": author,
            "author_handle": users.get(author, {}).get("handle", ""),
            "created_at": p["created_at"],
            "text": st["text"],
            "visibility": st["visibility"],
            "reactions": st["reactions"],
        })
    out.sort(key=lambda e: (e["created_at"], e["post_id"]), reverse=True)
    return out


def parse_cursor(cursor):
    if not isinstance(cursor, str) or not cursor.startswith(CURSOR_PREFIX):
        return None
    body = cursor[len(CURSOR_PREFIX):]
    if "|" not in body:
        return None
    ts, pid = body.split("|", 1)
    if not _dt_ok(ts) or not pid:
        return None
    return (ts, pid)


def make_cursor(entry):
    return "%s%s|%s" % (CURSOR_PREFIX, entry["created_at"], entry["post_id"])


def run_oracle(input_dir, as_of_override=None):
    users = load_users(input_dir)
    follows = load_follows(input_dir)
    blocks = load_pairs(input_dir, "blocks.csv")
    mutes = load_pairs(input_dir, "mutes.csv")
    events, posts, rejects = ingest(input_dir, users)
    ordered = _sorted_events(posts, events)
    state_cache = {}

    timelines = {}
    with open(os.path.join(input_dir, "requests", "requests.csv"), encoding="utf-8-sig", newline="") as fh:
        reqs = list(csv.DictReader(fh))

    for row in reqs:
        rid = (row.get("request_id") or "").strip()
        viewer = (row.get("viewer_id") or "").strip()
        as_of = (as_of_override or (row.get("as_of") or "").strip())
        cursor = (row.get("cursor") or "").strip()
        limit_raw = (row.get("limit") or "").strip()
        doc = {"request_id": rid, "viewer_id": viewer, "as_of": as_of}
        if not _date_ok(as_of):
            doc["error"] = "invalid_date"
            doc["entries"] = []
            doc["next_cursor"] = None
            timelines[rid] = doc
            continue
        if viewer not in users:
            doc["error"] = "unknown_viewer"
            doc["entries"] = []
            doc["next_cursor"] = None
            timelines[rid] = doc
            continue
        try:
            limit = int(limit_raw) if limit_raw else DEFAULT_LIMIT
        except ValueError:
            limit = 0
        if limit <= 0:
            doc["error"] = "invalid_limit"
            doc["entries"] = []
            doc["next_cursor"] = None
            timelines[rid] = doc
            continue
        limit = min(limit, MAX_LIMIT)
        key = None
        if cursor:
            key = parse_cursor(cursor)
            if key is None:
                doc["error"] = "invalid_cursor"
                doc["entries"] = []
                doc["next_cursor"] = None
                timelines[rid] = doc
                continue
        cutoff = _next_day(as_of)
        state = state_cache.get(cutoff)
        if state is None:
            state = _state_as_of(posts, ordered, cutoff)
            state_cache[cutoff] = state
        entries = visible_entries(input_dir, users, follows, blocks, mutes, posts, events, viewer, as_of, state)
        if key is not None:
            entries = [e for e in entries if (e["created_at"], e["post_id"]) < key]
        page = entries[:limit]
        doc["entries"] = page
        doc["next_cursor"] = make_cursor(page[-1]) if len(entries) > limit and page else None
        timelines[rid] = doc
    return {"timelines": timelines, "rejects": rejects}


def rejects_csv_rows(rejects):
    return [[r[c] for c in REJECT_COLUMNS] for r in rejects]
