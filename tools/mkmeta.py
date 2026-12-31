#!/usr/bin/env python3
"""生成 17043 的 meta.json 与 meta-files.json（sha256 全量清单，纯标准库 py3.9）。

用法：python3 tools/mkmeta.py [--check]
排除：.git/、__pycache__/、*.pyc、meta.json、meta-files.json、PROGRESS.log、checks/out/*.json、
      docs/runs/、checks/runs/、checks/trial_app*/（盲测试做现场）。
"""
import hashlib
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCLUDE_NAMES = {"meta.json", "meta-files.json", ".DS_Store", "PROGRESS.log"}
EXCLUDE_DIR_NAMES = {".git", "__pycache__", "trial_app", "trial_app_r2", "trial_app_r3"}
EXCLUDE_PREFIXES = ("checks/out/", "docs/runs/", "checks/runs/")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 16), b""):
            h.update(c)
    return h.hexdigest()


def walk_files():
    files = []
    for base, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIR_NAMES and not d.startswith("trial_app"))
        for n in sorted(names):
            if n in EXCLUDE_NAMES or n.endswith(".pyc"):
                continue
            full = os.path.join(base, n)
            rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
            if any(rel.startswith(p) for p in EXCLUDE_PREFIXES):
                continue
            files.append((rel, full))
    files.sort()
    return files


def check():
    mf = os.path.join(ROOT, "meta-files.json")
    doc = json.load(open(mf, encoding="utf-8"))
    on_disk = {rel: full for rel, full in walk_files()}
    listed = {e["path"]: e for e in doc["files"]}
    bad = [p for p, e in listed.items()
           if p not in on_disk or sha256_file(on_disk[p]) != e["sha256"]]
    extra = sorted(set(on_disk) - set(listed))
    print("check: listed=%d on_disk=%d mismatch=%d extra=%d" % (len(listed), len(on_disk),
                                                               len(bad), len(extra)))
    if bad:
        print("mismatch:", bad[:5])
    if extra:
        print("extra:", extra[:5])
    return 0 if not bad and not extra else 1


def main():
    if "--check" in sys.argv[1:]:
        return check()
    files = walk_files()
    entries = [{"path": rel, "bytes": os.path.getsize(full), "sha256": sha256_file(full)}
               for rel, full in files]
    mf = os.path.join(ROOT, "meta-files.json")
    listings = {
        "algorithm": "sha256",
        "count": len(entries),
        "total_bytes": sum(e["bytes"] for e in entries),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "root": "clawhunt-17043-social-feed-fanout",
        "files": entries,
    }
    with open(mf, "w", encoding="utf-8") as fh:
        json.dump(listings, fh, ensure_ascii=False, indent=1)
        fh.write("\n")

    meta_path = os.path.join(ROOT, "meta.json")
    meta = {}
    if os.path.isfile(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
        except ValueError:
            meta = {}
    meta.setdefault("problem_id", 17043)
    meta.setdefault("clawhunt_title", "[客户代发] B4 性能与容量工程·社交内容·困难·#08030")
    meta.setdefault("task_id", "#08030")
    meta.setdefault("category", "backend")
    meta.setdefault("difficulty", "hard")
    meta.setdefault("topic", "B4 性能与容量工程 · 社交内容 · 困难 · 关注流时间线扇出与容量重构")
    meta["meta_files"] = {"count": listings["count"], "total_bytes": listings["total_bytes"],
                          "algorithm": "sha256", "file": "meta-files.json",
                          "generated_at": listings["generated_at"]}
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    print("meta-files.json: %d files, %d bytes; meta.json written" % (len(entries),
                                                                     listings["total_bytes"]))
    back = json.load(open(mf, encoding="utf-8"))
    bad = [e["path"] for e in back["files"]
           if sha256_file(os.path.join(ROOT, e["path"])) != e["sha256"]]
    print("recheck: %d/%d ok, mismatch=%r" % (len(back["files"]) - len(bad), len(back["files"]), bad[:3]))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
