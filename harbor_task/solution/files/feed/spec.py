"""Reference solution for problem 17043: follow-feed fan-out and capacity.

Same CLI as the legacy script:

    python3 -m feed.cli run --input <dir> --out <dir> [--as-of YYYY-MM-DD] [--resume]

Phases: spec -> ingest -> plan/fanout -> serve -> report.
"""
import csv
import json
import os

from .storage import Store

EVENT_TYPES = ("post_created", "post_edited", "post_deleted", "visibility_changed", "reaction")
VISIBILITIES = ("public", "followers", "private")
REACTION_KINDS = ("like", "comment", "repost")
REJECT_COLUMNS = ["source_file", "row_no", "event_id", "event_type", "reason_code", "detail"]


# --------------------------------------------------------------------- helpers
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


def dt_ok(s):
    if not isinstance(s, str) or len(s) != 19 or s[4] != "-" or s[7] != "-" or s[10] != "T" \
            or s[13] != ":" or s[16] != ":":
        return False
    try:
        import datetime as _dt
        _dt.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]), int(s[17:19]))
    except ValueError:
        return False
    return True


def date_ok(s):
    if not isinstance(s, str) or len(s) != 10 or s[4] != "-" or s[7] != "-":
        return False
    try:
        import datetime as _dt
        _dt.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except ValueError:
        return False
    return True


def next_day(day):
    import datetime as _dt
    d = _dt.date(int(day[0:4]), int(day[5:7]), int(day[8:10])) + _dt.timedelta(days=1)
    return "%04d-%02d-%02dT00:00:00" % (d.year, d.month, d.day)


def load_spec(input_dir):
    with open(os.path.join(input_dir, "spec", "fanout.json"), encoding="utf-8") as fh:
        fanout = json.load(fh)
    with open(os.path.join(input_dir, "spec", "budgets.json"), encoding="utf-8") as fh:
        budgets = json.load(fh)
    return {
        "page_size_entries": int(fanout.get("page_size_entries", 64)),
        "celebrity_threshold": int(fanout.get("celebrity_follower_threshold", 200)),
        "segment_max_entries": int(fanout.get("segment_max_entries", 256)),
        "default_limit": int(fanout.get("default_limit", 20)),
        "max_limit": int(fanout.get("max_limit", 100)),
        "limits": budgets.get("limits", {}),
    }


def load_users(input_dir):
    users = {}
    with open(os.path.join(input_dir, "graph", "users.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            uid = (row.get("user_id") or "").strip()
            users[uid] = {"user_id": uid, "handle": (row.get("handle") or "").strip(),
                          "status": (row.get("status") or "active").strip() or "active"}
    return users


def load_follows(input_dir):
    rows = []
    with open(os.path.join(input_dir, "graph", "follows.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            rows.append({
                "follower_id": (row.get("follower_id") or "").strip(),
                "followee_id": (row.get("followee_id") or "").strip(),
                "followed_at": (row.get("followed_at") or "").strip(),
                "unfollowed_at": (row.get("unfollowed_at") or "").strip(),
            })
    return rows


def load_pairs(input_dir, name):
    out = set()
    path = os.path.join(input_dir, "graph", name)
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            a = (row.get("blocker_id") or row.get("muter_id") or "").strip()
            b = (row.get("blocked_id") or row.get("muted_id") or "").strip()
            out.add((a, b))
    return out


def load_requests(input_dir):
    with open(os.path.join(input_dir, "requests", "requests.csv"), encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def post_files(input_dir):
    root = os.path.join(input_dir, "posts")
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(".jsonl"):
                found.append(os.path.relpath(os.path.join(dirpath, f), input_dir).replace(os.sep, "/"))
    return sorted(found)


def fingerprint(input_dir, requests):
    import hashlib
    h = hashlib.sha256()
    for rel in post_files(input_dir) + ["graph/users.csv", "graph/follows.csv", "graph/blocks.csv",
                                         "graph/mutes.csv", "spec/fanout.json", "spec/budgets.json",
                                         "requests/requests.csv"]:
        p = os.path.join(input_dir, rel)
        h.update(rel.encode("utf-8"))
        if os.path.exists(p):
            h.update(str(os.path.getsize(p)).encode("utf-8"))
            with open(p, "rb") as fh:
                h.update(fh.read(4096))
    return h.hexdigest()[:32]


# ------------------------------------------------------------------ ingest
def ingest(input_dir, users):
    posts = {}
    rejects = []
    seen = set()
    seq = 0
    for rel in post_files(input_dir):
        with open(os.path.join(input_dir, rel), "r", encoding="utf-8") as fh:
            row_no = 0
            for raw in fh:
                if not raw.strip():
                    continue
                row_no += 1
                try:
                    ev = json.loads(raw)
                except ValueError:
                    rejects.append([rel, str(row_no), "", "", "malformed_record", "json"])
                    continue
                if not isinstance(ev, dict):
                    rejects.append([rel, str(row_no), "", "", "malformed_record", "json_not_object"])
                    continue

                def rej(code, detail, _ev=ev, _rel=rel, _rn=row_no):
                    rejects.append([_rel, str(_rn), _s(_ev.get("event_id")).strip(),
                                    _s(_ev.get("event_type")).strip(), code, detail])

                eid = _s(ev.get("event_id")).strip()
                if not eid:
                    rej("missing_field", "event_id")
                    continue
                if eid in seen:
                    rej("duplicate_event_id", eid)
                    continue
                seen.add(eid)
                etime = _s(ev.get("event_time")).strip()
                etype = _s(ev.get("event_type")).strip()
                pid = _s(ev.get("post_id")).strip()
                if not etime:
                    rej("missing_field", "event_time")
                    continue
                if not etype:
                    rej("missing_field", "event_type")
                    continue
                if not pid:
                    rej("missing_field", "post_id")
                    continue
                if not dt_ok(etime):
                    rej("invalid_datetime", "event_time")
                    continue
                if etype not in EVENT_TYPES:
                    rej("unknown_event_type", etype)
                    continue

                if etype == "post_created":
                    author = _s(ev.get("author_id")).strip()
                    created = _s(ev.get("created_at")).strip()
                    vis = _s(ev.get("visibility")).strip()
                    if not author:
                        rej("missing_field", "author_id")
                        continue
                    if "text" not in ev or ev.get("text") is None or not isinstance(ev.get("text"), str):
                        rej("missing_field", "text")
                        continue
                    if not created:
                        rej("missing_field", "created_at")
                        continue
                    if not dt_ok(created):
                        rej("invalid_datetime", "created_at")
                        continue
                    if not vis:
                        rej("missing_field", "visibility")
                        continue
                    if vis not in VISIBILITIES:
                        rej("unknown_visibility", vis)
                        continue
                    if author not in users:
                        rej("unknown_user", author)
                        continue
                    if pid in posts:
                        rej("duplicate_post_id", pid)
                        continue
                    posts[pid] = {"post_id": pid, "author_id": author, "created_at": created,
                                  "text": ev.get("text"), "visibility": vis, "changes": []}
                    continue

                if pid not in posts:
                    rej("unknown_post", pid)
                    continue

                if etype == "post_edited":
                    if "text" not in ev or ev.get("text") is None or not isinstance(ev.get("text"), str):
                        rej("missing_field", "text")
                        continue
                    payload = ev.get("text")
                elif etype == "visibility_changed":
                    vis = _s(ev.get("visibility")).strip()
                    if not vis:
                        rej("missing_field", "visibility")
                        continue
                    if vis not in VISIBILITIES:
                        rej("unknown_visibility", vis)
                        continue
                    payload = vis
                elif etype == "reaction":
                    kind = _s(ev.get("kind")).strip()
                    if kind not in REACTION_KINDS:
                        rej("unknown_reaction_kind", kind)
                        continue
                    delta = ev.get("delta", 1)
                    if isinstance(delta, bool) or not isinstance(delta, int):
                        rej("invalid_delta", _s(delta))
                        continue
                    payload = (kind, delta)
                else:
                    payload = None
                seq += 1
                posts[pid]["changes"].append((etime, seq, etype, payload))

    for p in posts.values():
        p["changes"].sort(key=lambda c: (c[0], c[1]))
    return posts, rejects
