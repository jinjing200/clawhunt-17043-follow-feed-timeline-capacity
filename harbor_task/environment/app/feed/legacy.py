"""Legacy one-file feed builder for the social follow-feed service.

It runs end to end and writes the files downstream reads, but capacity review
listed these defects:

  * loads every post event of every author into memory, then for each request
    walks the whole list again -> entries scanned grows with total posts;
  * ignores ``as_of``: edits, deletions and visibility changes that happen
    later are applied to every request;
  * ignores ``graph/blocks.csv`` and ``graph/mutes.csv``;
  * no validation and no rejects: a malformed line either crashes the run or is
    silently skipped, duplicate event ids are applied twice;
  * orders by created_at only (ties keep file order), ignores post_id;
  * ignores the cursor and returns the first ``limit`` rows for every page;
  * reads the request limit as-is (no default, no cap);
  * rewrites the whole inbox of a viewer on every run and never compacts it;
  * writes nothing for --resume: a re-run starts from scratch.
"""
import csv
import json
import os

from .storage import Store


def _load_all(input_dir):
    posts = []
    root = os.path.join(input_dir, "posts")
    for name in sorted(os.listdir(root)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(root, name), "r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("event_type") == "post_created":
                    posts.append(ev)
    return posts


def run_legacy(input_dir, out_dir, as_of=None, resume=False):
    posts = _load_all(input_dir)
    users = {}
    with open(os.path.join(input_dir, "graph", "users.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            users[row["user_id"].strip()] = row["handle"].strip()
    follows = []
    with open(os.path.join(input_dir, "graph", "follows.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            follows.append((row["follower_id"].strip(), row["followee_id"].strip()))

    store = Store(os.path.join(out_dir, "store"), page_size_entries=64)
    for viewer, author in sorted(set(follows)):
        entries = [{"post_id": p.get("post_id"), "author_id": p.get("author_id"),
                    "created_at": p.get("created_at"), "text": p.get("text"),
                    "visibility": p.get("visibility")} for p in posts if p.get("author_id") == author]
        store.write_segment("inbox/%s/all.jsonl" % viewer, entries)

    os.makedirs(os.path.join(out_dir, "timelines"), exist_ok=True)
    with open(os.path.join(input_dir, "requests", "requests.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            viewer = row["viewer_id"].strip()
            limit = int(row["limit"] or 20)
            entries = []
            for name in store.list_segments("inbox/%s/" % viewer):
                entries.extend(store.read_segment(name))
            entries.sort(key=lambda e: e["created_at"], reverse=True)
            page = entries[:limit]
            doc = {"request_id": row["request_id"].strip(), "viewer_id": viewer,
                   "as_of": row.get("as_of", ""), "entries": page, "next_cursor": None}
            with open(os.path.join(out_dir, "timelines", "%s.json" % doc["request_id"]), "w", encoding="utf-8") as out:
                json.dump(doc, out, ensure_ascii=False, sort_keys=True, indent=2)
                out.write("\n")

    with open(os.path.join(out_dir, "rejects.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write("source_file,row_no,event_id,event_type,reason_code,detail\n")

    metrics = {"store": store.stats(), "phase_seconds": {}}
    with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, sort_keys=True, indent=2)
        fh.write("\n")
    with open(os.path.join(out_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "complete": True}, fh, ensure_ascii=False, sort_keys=True, indent=2)
        fh.write("\n")
    return 0
