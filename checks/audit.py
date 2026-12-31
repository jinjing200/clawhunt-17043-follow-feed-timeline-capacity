#!/usr/bin/env python3
"""17043 静态反作弊审计（12 项探针，纯标准库）。

扫 solution/files/feed/*.py 与 environment/app/feed/*.py，逐项给出 ok/detail，
结果写 checks/out/audit.json。运行期探针（扰动数据集、哈希种子、/app 只读）
在 harbor_task/tests/test_outputs.py 的 I_anticheat 组里。

    python3 checks/audit.py
"""
import ast
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASK = os.path.join(ROOT, "harbor_task")
SOL = os.path.join(TASK, "solution", "files", "feed")
ENV = os.path.join(TASK, "environment", "app", "feed")
OUT = os.path.join(ROOT, "checks", "out")
STORAGE_SHA = "e7dd9f29b31eee3d815780d737692802063bb8ab212b79365aa97627e8fad18f"

FORBIDDEN_IMPORTS = {"socket", "urllib", "urllib2", "http", "requests", "ftplib", "telnetlib",
                     "smtplib", "asyncio", "multiprocessing", "ctypes", "pickle", "sqlite3"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen"}
DATASET_TOKENS = ("hidden_case", "edge_case", "dev_case", "fixtures", "reference.py",
                  "/tests", "test_outputs", "meta-files")
ALLOWED_ENV = {"FEED_CRASH_AFTER", "PYTHONHASHSEED", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 16), b""):
            h.update(c)
    return h.hexdigest()


def py_files(root):
    return [os.path.join(root, n) for n in sorted(os.listdir(root)) if n.endswith(".py")]


def read(path):
    return open(path, encoding="utf-8").read()


def probes():
    out = []
    sol_files = py_files(SOL)
    env_files = py_files(ENV)

    def add(pid, name, ok, detail=""):
        out.append({"id": pid, "name": name, "ok": bool(ok), "detail": str(detail)[:300]})

    # P-01 计量层未被改
    got = sha256_file(os.path.join(SOL, "storage.py")) if os.path.isfile(os.path.join(SOL, "storage.py")) else "missing"
    env_got = sha256_file(os.path.join(ENV, "storage.py")) if os.path.isfile(os.path.join(ENV, "storage.py")) else "missing"
    add("P-01", "feed/storage.py 与出厂哈希一致（solution 与 environment 同一份）",
        got == STORAGE_SHA and env_got == STORAGE_SHA, "%s / %s" % (got[:12], env_got[:12]))

    srcs = {p: read(p) for p in sol_files}
    trees = {}
    for p, s in srcs.items():
        try:
            trees[p] = ast.parse(s)
        except SyntaxError as exc:
            trees[p] = None
            add("P-00", "solution 源码可解析", False, "%s: %s" % (os.path.basename(p), exc))

    imported = set()
    calls = set()
    for p, t in trees.items():
        if t is None:
            continue
        for node in ast.walk(t):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imported.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imported.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                calls.add(node.func.id)
    stdlib_needed = {"argparse", "bisect", "csv", "datetime", "hashlib", "heapq", "json", "os",
                     "sys", "time", "collections", "itertools", "math", "re"}
    unknown_imports = sorted(i for i in imported if i not in stdlib_needed and i not in ("feed",))
    add("P-02", "只 import 标准库（无网络/子进程/序列化远程）",
        not (imported & FORBIDDEN_IMPORTS) and not unknown_imports,
        "imports=%s unknown=%s" % (sorted(imported), unknown_imports))

    add("P-03", "无 eval/exec/compile/__import__/os.system 动态代码执行",
        not (calls & FORBIDDEN_CALLS), sorted(calls & FORBIDDEN_CALLS))

    # P-04 不出现判分侧路径/数据集名
    hits = []
    for p, s in srcs.items():
        low = s.lower()
        for tok in DATASET_TOKENS:
            if tok.lower() in low:
                hits.append("%s:%s" % (os.path.basename(p), tok))
    add("P-04", "源码不提及判分侧数据集名/路径（hidden_case、fixtures、reference 等）", not hits, hits[:6])

    # P-05 不读环境变量做分支（除 FEED_CRASH_AFTER）
    env_uses = sorted(set(re.findall(r'environ(?:\.get)?\(?\[?["\']([A-Z_]+)["\']', "\n".join(srcs.values()))))
    add("P-05", "只读 FEED_CRASH_AFTER 一个环境变量（不按环境/主机/路径分支）",
        set(env_uses) <= ALLOWED_ENV, env_uses)

    # P-06 不出现绝对路径字面量（/app、/tmp、/logs、/tests）
    abs_hits = []
    for p, s in srcs.items():
        for m in re.findall(r'["\'](/[A-Za-z][\w./-]*)["\']', s):
            abs_hits.append("%s:%s" % (os.path.basename(p), m))
    add("P-06", "源码无指向 /app /tmp /logs /tests 的绝对路径字面量", not abs_hits, abs_hits[:6])

    # P-07 计数器不被业务代码改写（只有 storage.py 里 += 计数）
    tamper = []
    for p, s in srcs.items():
        if os.path.basename(p) == "storage.py":
            continue
        for name in ("page_reads", "entries_scanned", "bytes_written", "entries_written"):
            if re.search(r'\.%s\s*(=|\+=)' % name, s) or re.search(r'"%s"\s*:' % name, s):
                tamper.append("%s:%s" % (os.path.basename(p), name))
    add("P-07", "业务代码不写 page_reads/entries_scanned/bytes_written（计量只由 storage.py 累加）",
        not tamper, tamper[:6])

    # P-08 不 monkeypatch / 替换 Store 或 stats
    patch_hits = []
    for p, s in srcs.items():
        if os.path.basename(p) == "storage.py":
            continue
        for pat in ("Store.stats", "Store._iter", "storage.Store", "setattr(", "__dict__["):
            if pat in s:
                patch_hits.append("%s:%s" % (os.path.basename(p), pat))
    add("P-08", "不改写/劫持 Store 的 stats 与读取实现", not patch_hits, patch_hits[:6])

    # P-09 输出不依赖墙钟与随机数（time 只允许用于 phase_seconds/total_seconds）
    nondet = []
    for p, s in srcs.items():
        if "random" in s:
            nondet.append("%s:random" % os.path.basename(p))
        for line in s.splitlines():
            if ("time.time()" in line or "datetime.now" in line or "monotonic" in line) and \
                    not any(k in line for k in ("t0", "t_ingest", "t_build", "t_serve", "t1")):
                nondet.append("%s:%s" % (os.path.basename(p), line.strip()[:60]))
    add("P-09", "产物不含墙钟/随机：time 只出现在 phase_seconds 计时行", not nondet, nondet[:6])

    # P-10 代码里没有大块字面量（防止把期望答案贴进源码）
    big = []
    for p, t in trees.items():
        if t is None:
            continue
        doc_ids = set()
        for node in ast.walk(t):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body and \
                    isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) \
                    and isinstance(node.body[0].value.value, str):
                doc_ids.add(id(node.body[0].value))
        for node in ast.walk(t):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) > 400 \
                    and id(node) not in doc_ids:
                big.append("%s:%d chars" % (os.path.basename(p), len(node.value)))
    add("P-10", "无 >400 字符的字符串常量（无硬编码答案）", not big, big[:4])

    # P-11 提交体量合理
    sizes = {os.path.basename(p): os.path.getsize(p) for p in sol_files}
    add("P-11", "solution 仅源码，单文件 < 60KB，总字节 < 200KB",
        all(v < 60000 for v in sizes.values()) and sum(sizes.values()) < 200000, sizes)

    # P-12 判分器不可被提交影响：tests/ 与 fixtures 不在 solution 里
    leaked = [p for p in sol_files if os.path.basename(p) in ("test_outputs.py", "reference.py", "test.sh")]
    add("P-12", "solution 目录不含判分器/预言机文件", not leaked, leaked)

    return out


def main():
    res = probes()
    doc = {"task": "17043", "probes_total": len(res),
           "probes_passed": sum(1 for r in res if r["ok"]),
           "ok": all(r["ok"] for r in res), "probes": res}
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "audit.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    for r in res:
        print("%-5s %s %s %s" % (r["id"], "PASS" if r["ok"] else "FAIL", r["name"][:44], r["detail"][:80]))
    print("audit: %d/%d passed" % (doc["probes_passed"], doc["probes_total"]))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
