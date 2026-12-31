#!/usr/bin/env python3
"""Single-point mutation suite for the 17043 reference solution.

Each mutant patches exactly one expression in solution/files/feed/*.py,
installs it over a copy of environment/app and re-runs
harbor_task/tests/test_outputs.py.  A mutant is "caught" when the verifier's
reward drops to 0 (rc != 0 and at least one CHECK failed).  The equivalence
mutant must still pass 80/80.

    python3 checks/mutation.py            # runs all, writes checks/out/mutants.json
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASK = os.path.join(ROOT, "harbor_task")
FIXTURES = os.path.join(TASK, "tests", "fixtures")
TEST = os.path.join(TASK, "tests", "test_outputs.py")
ENV_APP = os.path.join(TASK, "environment", "app")
SOL = os.path.join(TASK, "solution", "files", "feed")
OUT = os.path.join(ROOT, "checks", "out")

# (id, file, old, new, expect, description)
MUTANTS = [
    ("MUT-01", "engine.py",
     '        if t >= cutoff:\n            break',
     '        if t > cutoff:\n            break',
     "fail", "状态快照边界：t == cutoff（次日 00:00:00）的反应被算进 as_of 当天的结果"),
    ("MUT-02", "engine.py",
     '        if react[k] < 0:\n            react[k] = 0',
     '        if False:\n            react[k] = 0',
     "fail", "反应计数不夹到 0：净值为负的 like/comment/repost 原样输出"),
    ("MUT-03", "engine.py",
     '        return self.key > other.key',
     '        return self.key < other.key',
     "fail", "归并堆的方向反了：每页给出最旧而不是最新的条目"),
    ("MUT-04", "engine.py",
     'inbox = {}\n    for author in sorted(by_author):\n        if author in celebrity:\n            continue',
     'inbox = {}\n    for author in sorted(by_author):\n        if False:\n            continue',
     "fail", "推拉混合失效：大 V 也做同步写扩散，写入字节数爆预算"),
    ("MUT-05", "engine.py",
     '            if (v, author) in blocks or (author, v) in blocks or (v, author) in mutes:\n                continue',
     '            if False:\n                continue',
     "fail", "推模式下忽略屏蔽与静音关系"),
    ("MUT-06", "engine.py",
     '            if fu <= created and (not un or created < un):',
     '            if fu <= created:',
     "fail", "关注窗口忽略取关时间：取关之后发的帖仍可见"),
    ("EQ-02", "engine.py",
     '        if p["created_at"] >= cutoff:\n            continue',
     '        if p["created_at"] > cutoff:\n            continue',
     "pass", "等价变异：服务阶段的 created_at>=cutoff 守卫删松一格——切片时 hi=bisect_left(cutoff) 已经把 cutoff 之上的条目挡在外面，产物不变"),
    ("MUT-08", "engine.py",
     '        if deleted or svis == "private":\n            continue',
     '        if deleted:\n            continue',
     "fail", "visibility=private 的帖子在时间线里泄漏"),
    ("MUT-09", "engine.py",
     '        if author != viewer and not ctx["follow_ok"](viewer, author, p["created_at"]):\n            continue',
     '        if False:\n            continue',
     "fail", "服务阶段不再校验关注窗口：取关/关注前的帖子混进时间线"),
    ("MUT-10", "engine.py",
     '        if key is not None:\n            hi = min(hi, bisect.bisect_left(src_keys, key))',
     '        if key is not None:\n            hi = min(hi, bisect.bisect_right(src_keys, key))',
     "fail", "游标边界闭区间：翻页第一行重复上一页最后一行"),
    ("MUT-11", "engine.py",
     '        if users.get(author, {}).get("status", "active") != "active":\n            continue',
     '        if False:\n            continue',
     "fail", "停用账号（suspended）的文章仍然被发放"),
    ("MUT-12", "engine.py",
     '    doc["next_cursor"] = make_cursor(page[-1]) if len(out) > limit and page else None',
     '    doc["next_cursor"] = make_cursor(page[-1]) if len(out) >= limit and page else None',
     "fail", "最后一页仍给出 next_cursor（多给一个游标）"),
    ("MUT-13", "engine.py",
     '            self.buf = got[::-1]',
     '            self.buf = got',
     "fail", "分段向后读时没有倒序：同段内条目顺序变成旧→新"),
    ("MUT-14", "engine.py",
     '    limit = min(limit, sp["max_limit"])',
     '    limit = limit',
     "fail", "不再按 spec.max_limit 截断 limit（limit=500 的请求多返回条目）"),
    ("MUT-15", "spec.py",
     '                if eid in seen:\n                    rej("duplicate_event_id", eid)\n                    continue',
     '                if False:\n                    rej("duplicate_event_id", eid)\n                    continue',
     "fail", "重复 event_id 不再被拒，改为重复应用（编辑/反应算两遍）"),
    ("MUT-16", "spec.py",
     '                    if pid in posts:\n                        rej("duplicate_post_id", pid)\n                        continue',
     '                    if False:\n                        rej("duplicate_post_id", pid)\n                        continue',
     "fail", "重复 post_id 不再被拒，后到的 post_created 覆盖先到的正文"),
    ("MUT-17", "spec.py",
     '                    if kind not in REACTION_KINDS:\n                        rej("unknown_reaction_kind", kind)\n                        continue',
     '                    if False:\n                        rej("unknown_reaction_kind", kind)\n                        continue',
     "fail", "未知 reaction kind 不再进 rejects"),
    ("MUT-18", "spec.py",
     '                    if vis not in VISIBILITIES:\n                        rej("unknown_visibility", vis)\n                        continue\n                    if author not in users:',
     '                    if False:\n                        rej("unknown_visibility", vis)\n                        continue\n                    if author not in users:',
     "fail", "visibility 取值不在枚举内也不再被拒"),
    ("MUT-19", "engine.py",
     '        "store": store.stats(),',
     '        "store": dict(store.stats(), entries_scanned=1, page_reads=1, bytes_written=1),',
     "fail", "自报假账：metrics.json 里的 store 计数器被改写成 1，判分器侧的独立计数（verifier tally）对不上"),
    ("MUT-20", "engine.py",
     '        elif etype == "reaction":\n            kind, delta = payload\n            react[kind] += delta',
     '        elif etype == "reaction":\n            kind, delta = payload\n            react[kind] = max(0, react[kind] + delta)',
     "fail", "反应计数逐次夹 0（而不是先求和再 max(0, 和)）：先 -5 再 +3 的 repost 应得 0，逐次夹会得 3"),
    ("MUT-21", "spec.py",
     '                        rej("invalid_delta", _s(delta))',
     '                        rej("invalid_delta", json.dumps(delta, ensure_ascii=False))',
     "fail", "rejects.csv 的 detail 被 JSON 编码（\"1\" 写成 \"\\\"1\\\"\"）：与 r2 试做同一处错，detail 必须逐字一致"),
    ("MUT-22", "spec.py",
     '                    rejects.append([rel, str(row_no), "", "", "malformed_record", "json_not_object"])',
     '                    rejects.append([rel, str(row_no), "", "", "malformed_record", "json"])',
     "fail", "合法 JSON 但不是对象时 detail 写成 json（应 json_not_object）"),
    ("EQ-01", "engine.py",
     'def _dumps(obj):\n    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\\n"',
     'def _dumps(obj):\n    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1) + "\\n"',
     "pass", "等价变异：输出缩进 2→1 空格，解析后的文档与判分口径完全一致"),
]


def run_suite(app_dir):
    env = dict(os.environ, APP_DIR=app_dir, FIXTURES_DIR=FIXTURES, PYTHON=sys.executable)
    t0 = time.time()
    p = subprocess.run([sys.executable, TEST], env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
    total = passed = failed = None
    failed_ids = []
    for line in p.stdout.splitlines():
        if line.startswith("SUMMARY|"):
            fields = dict(kv.split("=", 1) for kv in line.split("|")[1:])
            total, passed, failed = int(fields["total"]), int(fields["passed"]), int(fields["failed"])
        elif line.startswith("CHECK|"):
            parts = line.split("|")
            if len(parts) > 3 and parts[3] != "PASS":
                failed_ids.append(parts[1])
    return {"rc": p.returncode, "total": total, "passed": passed, "failed": failed,
            "failed_ids": failed_ids, "secs": round(time.time() - t0, 2),
            "tail": "\n".join(p.stdout.splitlines()[-3:])}


def make_app(workdir, mutate=None):
    app = os.path.join(workdir, "app")
    shutil.copytree(ENV_APP, app)
    shutil.rmtree(os.path.join(app, "feed"))
    shutil.copytree(SOL, os.path.join(app, "feed"))
    if mutate is not None:
        mid, fname, old, new, expect, desc = mutate
        path = os.path.join(app, "feed", fname)
        src = open(path, encoding="utf-8").read()
        n = src.count(old)
        if n != 1:
            raise SystemExit("mutant %s: pattern occurs %d times in %s" % (mid, n, fname))
        open(path, "w", encoding="utf-8").write(src.replace(old, new))
    return app


def run_all(mutants=None):
    results = []
    for mut in (mutants if mutants is not None else MUTANTS):
        work = tempfile.mkdtemp(prefix="mut17043_%s_" % mut[0])
        try:
            app = make_app(work, mut)
            res = run_suite(app)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if mut[4] == "fail":
            caught = res["rc"] != 0 and bool(res["failed"])
        else:
            caught = res["rc"] == 0 and res["failed"] == 0
        results.append({
            "id": mut[0], "file": mut[1], "description": mut[5], "expected": mut[4],
            "verdict": (("caught" if caught else "survived") if mut[4] == "fail"
                        else ("still_passing" if caught else "regressed")),
            "ok": bool(caught),
            "rc": res["rc"], "checks_total": res["total"], "checks_passed": res["passed"],
            "checks_failed": res["failed"], "failed_check_ids": res["failed_ids"][:8],
            "seconds": res["secs"],
        })
    return results


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    if only:
        picks = [m for m in MUTANTS if m[0] in only]
        res = run_all(picks)
        path = os.path.join(OUT, "mutants.json")
        old = []
        if os.path.isfile(path):
            old = json.load(open(path, encoding="utf-8"))
        by_id = {r["id"]: r for r in old}
        for r in res:
            by_id[r["id"]] = r
        order = [m[0] for m in MUTANTS]
        res = [by_id[i] for i in order if i in by_id]
    else:
        res = run_all()
    with open(os.path.join(OUT, "mutants.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    killed = sum(1 for r in res if r["expected"] == "fail" and r["ok"])
    total_fail = sum(1 for r in res if r["expected"] == "fail")
    eq_ok = all(r["ok"] for r in res if r["expected"] == "pass")
    for r in res:
        print("%s %-8s %s passed=%s failed=%s %s" % (r["id"], r["verdict"], r["expected"],
                                                      r["checks_passed"], r["checks_failed"],
                                                      r["description"][:40]))
    print("killed %d/%d, equivalence mutants ok=%s" % (killed, total_fail, eq_ok))
    sys.exit(0 if killed == total_fail and eq_ok else 1)
