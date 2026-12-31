#!/usr/bin/env python3
"""Verifier for problem 17043: 社交内容平台关注流时间线的扇出与容量工程.

Runs the submitted CLI

    python3 -m feed.cli run --input <dir> --out <dir> [--as-of YYYY-MM-DD] [--resume]

in APP_DIR (default /app) on three datasets that live in tests/fixtures and
are NOT visible to the solver:

  edge_case    16 requests - one minimal example per rule (boundaries)
  dev_case     40 requests - visible dataset, also copied to /app/data/dev
  hidden_case  1260 requests, 600 users, 24 celebrity authors, 6 post files

and checks, for each dataset, that every timeline document and rejects.csv
equal the output of the independent oracle (fixtures/reference.py), that the
store counters (tallied by the verifier itself, and required to equal the
values the submission reports in metrics.json) and the externally measured
wall clock / peak RSS stay inside spec/budgets.json, that two runs are byte-identical (hash-seed independent),
that a run killed with FEED_CRASH_AFTER and then resumed converges to the
clean-run bytes, that --as-of overrides the per-request date, and that the
metering layer (feed/storage.py) was not modified.

Each check prints:  CHECK|<id>|<group>|PASS/FAIL|<name>|<detail>
Last line:          SUMMARY|total=N|passed=N|failed=N
Exit code 0 only if every check passes.  Stdlib only (python3.9+).
"""
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.environ.get("APP_DIR") or "/app"
FIXTURES = os.environ.get("FIXTURES_DIR") or os.path.join(HERE, "fixtures")
PYTHON = os.environ.get("PYTHON") or sys.executable

sys.path.insert(0, FIXTURES)
import reference  # noqa: E402

CASES = [("edge", "edge_case"), ("dev", "dev_case"), ("hidden", "hidden_case")]
REJECT_COLUMNS = ["source_file", "row_no", "event_id", "event_type", "reason_code", "detail"]
REASON_CODES = set(["malformed_record", "missing_field", "invalid_datetime", "unknown_event_type",
                    "unknown_user", "unknown_post", "duplicate_event_id", "duplicate_post_id",
                    "unknown_visibility", "unknown_reaction_kind", "invalid_delta"])
STORAGE_SHA256 = "e7dd9f29b31eee3d815780d737692802063bb8ab212b79365aa97627e8fad18f"
DOC_KEYS = ["request_id", "viewer_id", "as_of", "entries", "next_cursor"]
ENTRY_KEYS = ["post_id", "author_id", "author_handle", "created_at", "text", "visibility", "reactions"]
REACTION_KEYS = ["like", "comment", "repost"]

WRAP = r'''
import atexit, json, os, resource, runpy, sys
rss_file = sys.argv[1]
tally_file = sys.argv[2]
nonce = sys.argv[3]
mod = sys.argv[4]
sys.path.insert(0, os.getcwd())
sys.argv = [mod] + sys.argv[5:]
tally = {"entries_scanned": 0, "page_reads": 0, "bytes_written": 0,
         "entries_written": 0, "segments_written": 0, "instances": 0}
if tally_file != "-":
    import feed.storage as _fs
    _Base = _fs.Store

    class _MeteredStore(_Base):
        # Verifier-side tally with the same accounting rules as feed/storage.py,
        # kept outside the submission's objects so metrics.json cannot fake it.
        def __init__(self, *a, **k):
            _Base.__init__(self, *a, **k)
            tally["instances"] += 1

        def write_segment(self, name, entries):
            entries = list(entries)
            tally["bytes_written"] += len("".join(_fs._dumps(e) + "\n" for e in entries).encode("utf-8"))
            tally["entries_written"] += len(entries)
            tally["segments_written"] += 1
            return _Base.write_segment(self, name, entries)

        def append_segment(self, name, entries):
            entries = list(entries)
            tally["bytes_written"] += len("".join(_fs._dumps(e) + "\n" for e in entries).encode("utf-8"))
            tally["entries_written"] += len(entries)
            return _Base.append_segment(self, name, entries)

        def _iter(self, name, start, limit):
            # delegate to the shipped reader (it keeps the submission's own
            # counters) and tally the same yields on the verifier side
            yielded = 0
            for entry in _Base._iter(self, name, start, limit):
                yielded += 1
                tally["entries_scanned"] += 1
                if (yielded - 1) % self.page_size == 0:
                    tally["page_reads"] += 1
                yield entry

    _fs.Store = _MeteredStore

    def _dump_tally():
        try:
            with open(tally_file, "w", encoding="utf-8") as fh:
                json.dump({"nonce": nonce, "tally": tally}, fh, sort_keys=True)
        except OSError:
            pass
    atexit.register(_dump_tally)
rc = 0
try:
    runpy.run_module(mod, run_name="__main__")
except SystemExit as e:
    rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
kb = ru / 1024.0 if sys.platform == "darwin" else float(ru)
open(rss_file, "w").write(json.dumps({"rc": rc, "maxrss_kb": kb}))
sys.exit(rc)
'''

_checks = []
_tmp = []
_oracle_cache = {}


def ck(cid, group, name, cond, detail=""):
    ok = bool(cond)
    _checks.append((cid, group, ok))
    sys.stdout.write("CHECK|%s|%s|%s|%s|%s\n" % (cid, group, "PASS" if ok else "FAIL", name,
                                                str(detail).replace("\n", " ")[:300]))
    sys.stdout.flush()
    return ok


def tmpdir(tag):
    d = tempfile.mkdtemp(prefix="feed17043_%s_" % tag)
    _tmp.append(d)
    return d


def child_env(extra=None, drop=("FIXTURES_DIR", "VERIFIER_LOG_DIR")):
    env = dict(os.environ)
    for k in drop:
        env.pop(k, None)
    if extra:
        env.update(extra)
    return env


def run_cli(input_dir, out_dir, extra=(), env_extra=None, timeout=600, measure=False, meter=False):
    """Run the submitted CLI.  With measure=True the CLI is started through a
    tiny wrapper that records its own peak RSS (ru_maxrss) after the run; with
    meter=True the same wrapper also keeps a verifier-side tally of the store
    counters (entries_scanned / page_reads / bytes_written) that the submission
    cannot write to, so metrics.json cannot fake them."""
    args = ["run", "--input", input_dir, "--out", out_dir] + list(extra)
    env = child_env(env_extra)
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()
    rss_kb = None
    tally = None
    if measure or meter:
        base = os.path.dirname(out_dir.rstrip("/"))
        wrap = os.path.join(base, "wrap_measure.py")
        with open(wrap, "w", encoding="utf-8") as fh:
            fh.write(WRAP)
        rss_file = os.path.join(base, "rss.json")
        tally_file = os.path.join(base, "tally.json")
        nonce = hashlib.sha256(os.urandom(16)).hexdigest()[:16]
        if os.path.exists(tally_file):
            os.remove(tally_file)
        cmd = [PYTHON, wrap, rss_file, tally_file if meter else "-", nonce, "feed.cli"] + args
        p = subprocess.run(cmd, cwd=APP_DIR, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
        if os.path.isfile(rss_file):
            try:
                rss_kb = json.load(open(rss_file, encoding="utf-8")).get("maxrss_kb")
            except ValueError:
                rss_kb = None
        if meter and os.path.isfile(tally_file):
            try:
                doc = json.load(open(tally_file, encoding="utf-8"))
                if doc.get("nonce") == nonce:
                    tally = doc.get("tally")
            except ValueError:
                tally = None
    else:
        cmd = [PYTHON, "-m", "feed.cli"] + args
        p = subprocess.run(cmd, cwd=APP_DIR, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
    return {"rc": p.returncode, "secs": round(time.time() - t0, 3), "rss_kb": rss_kb,
            "tally": tally, "out": p.stdout[-400:], "err": p.stderr[-400:]}


def oracle(case, override=None):
    key = (case, override)
    if key not in _oracle_cache:
        _oracle_cache[key] = reference.run_oracle(os.path.join(FIXTURES, case), as_of_override=override)
    return _oracle_cache[key]


def read_doc(out_dir, rid):
    p = os.path.join(out_dir, "timelines", "%s.json" % rid)
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def read_metrics(out_dir):
    p = os.path.join(out_dir, "metrics.json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def read_state(out_dir):
    p = os.path.join(out_dir, "state.json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def read_lines(out_dir, name):
    p = os.path.join(out_dir, name)
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8", newline="") as fh:
        return list(csv.reader(fh))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_bytes(out_dir, sub="timelines"):
    """Deterministic digest of every file under out_dir/sub: name -> sha256."""
    root = os.path.join(out_dir, sub)
    out = {}
    if not os.path.isdir(root):
        return out
    for dirpath, _dirs, files in os.walk(root):
        for f in sorted(files):
            path = os.path.join(dirpath, f)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            out[rel] = sha256_file(path)
    return out


def differs(exp, got):
    """Return a short description of the first difference between two docs."""
    if got is None:
        return "missing document"
    for k in DOC_KEYS:
        if k in exp and exp[k] != got.get(k):
            return "key %s differs" % k
    if got.get("error") != exp.get("error"):
        return "error code %r != %r" % (got.get("error"), exp.get("error"))
    ee, ge = exp.get("entries") or [], got.get("entries") or []
    if len(ee) != len(ge):
        return "entries len %d != %d" % (len(ge), len(ee))
    for i, (a, b) in enumerate(zip(ee, ge)):
        if a != b:
            for k in a:
                if a.get(k) != (b or {}).get(k):
                    return "entry[%d].%s %r != %r" % (i, k, (b or {}).get(k), a.get(k))
            return "entry[%d] differs" % i
    if exp != got:
        extra = sorted(set(got) - set(exp))
        return "extra keys %s" % (extra[:4],)
    return ""


def app_snapshot():
    """Listing of APP_DIR without __pycache__ - used to prove the submission
    does not scribble into /app while serving."""
    snap = {}
    for dirpath, dirs, files in os.walk(APP_DIR):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith(".pyc"):
                continue
            p = os.path.join(dirpath, f)
            try:
                st = os.stat(p)
                snap[os.path.relpath(p, APP_DIR)] = (st.st_size, int(st.st_mtime))
            except OSError:
                pass
    return snap


# --------------------------------------------------------------------------- run
def main():
    runs = {}
    # ---- one clean run per dataset (hidden is measured for wall clock + RSS)
    for tag, case in CASES:
        out = os.path.join(tmpdir(tag + "_clean"), "out")
        env_extra = {"PYTHONHASHSEED": "0"}
        res = run_cli(os.path.join(FIXTURES, case), out, env_extra=env_extra,
                      measure=(tag in ("hidden", "dev")), meter=(tag in ("hidden", "dev")))
        runs[tag] = {"out": out, "res": res}

    # ============================================== A  envelope per dataset
    for tag, case in CASES:
        out, res = runs[tag]["out"], runs[tag]["res"]
        ora = oracle(case)
        exp_ids = sorted(ora["timelines"].keys())
        got_files = sorted(os.listdir(os.path.join(out, "timelines"))) if os.path.isdir(os.path.join(out, "timelines")) else []
        ck("A-%s-rc" % tag, "A_envelope", "exit code 0 on %s" % case, res["rc"] == 0, res["err"][-200:])
        ck("A-%s-count" % tag, "A_envelope", "one timeline doc per request on %s" % case,
           got_files == ["%s.json" % r for r in exp_ids], "%d files vs %d requests" % (len(got_files), len(exp_ids)))
        st = read_state(out)
        ck("A-%s-state" % tag, "A_envelope", "state.json complete=true on %s" % case,
           bool(st) and st.get("complete") is True)
        m = read_metrics(out)
        ck("A-%s-metrics" % tag, "A_envelope", "metrics.json carries store counters and request count on %s" % case,
           bool(m) and isinstance(m.get("store"), dict) and m.get("requests") == len(exp_ids)
           and m.get("complete") is True)
        rows = read_lines(out, "rejects.csv")
        ck("A-%s-rejhead" % tag, "A_envelope", "rejects.csv header exact on %s" % case,
           bool(rows) and rows[0] == REJECT_COLUMNS, rows[0] if rows else None)

    # ============================================== B  correctness vs oracle
    for tag, case in CASES:
        out = runs[tag]["out"]
        ora = oracle(case)
        bad = []
        for rid, exp in sorted(ora["timelines"].items()):
            got = read_doc(out, rid)
            if got != exp:
                bad.append((rid, differs(exp, got)))
        ck("B-%s-docs" % tag, "B_oracle", "all %d timeline docs equal the oracle on %s" % (len(ora["timelines"]), case),
           not bad, bad[:3])

    # per-request checks on edge (each rule has its own request there)
    out_e = runs["edge"]["out"]
    ora_e = oracle("edge_case")
    for rid in sorted(ora_e["timelines"]):
        exp = ora_e["timelines"][rid]
        n_ent = len(exp.get("entries") or [])
        ck("C-%s" % rid, "C_edge_rules", "%s (viewer %s as_of %s limit entries %d%s)" % (
            rid, exp.get("viewer_id"), exp.get("as_of"), n_ent,
            ", error=" + exp["error"] if exp.get("error") else ""),
           read_doc(out_e, rid) == exp, differs(exp, read_doc(out_e, rid)))

    # hidden: pagination chains and celebrity coverage
    out_h = runs["hidden"]["out"]
    ora_h = oracle("hidden_case")
    chained = [r for r in ora_h["timelines"] if "c" in r]
    bad_chain = [r for r in chained if read_doc(out_h, r) != ora_h["timelines"][r]]
    ck("C-hidden-chains", "C_edge_rules", "all %d cursor-chained requests on hidden match" % len(chained),
       not bad_chain, bad_chain[:3])
    nxt = sum(1 for d in ora_h["timelines"].values() if d.get("next_cursor"))
    got_nxt = sum(1 for r in ora_h["timelines"]
                  if (read_doc(out_h, r) or {}).get("next_cursor") == ora_h["timelines"][r].get("next_cursor"))
    ck("C-hidden-cursors", "C_edge_rules", "next_cursor identical on all %d hidden requests (%d non-null)" % (
        len(ora_h["timelines"]), nxt), got_nxt == len(ora_h["timelines"]), "%d/%d" % (got_nxt, len(ora_h["timelines"])))

    # rejects row-for-row on all three datasets
    for tag, case in CASES:
        ora = oracle(case)
        exp_rows = [REJECT_COLUMNS] + [[r[c] for c in REJECT_COLUMNS] for r in ora["rejects"]]
        got_rows = read_lines(runs[tag]["out"], "rejects.csv")
        ck("B-%s-rejects" % tag, "B_oracle", "rejects.csv row-for-row equal on %s (%d rows)" % (case, len(exp_rows) - 1),
           got_rows == exp_rows, "first diff: %s" % (next((str(a) + " != " + str(b) for a, b in zip(got_rows or [], exp_rows) if a != b), "len %s" % (len(got_rows or []))),))

    rows_e = read_lines(out_e, "rejects.csv") or [[]]
    codes = set(r[4] for r in rows_e[1:] if len(r) > 4)
    ck("D-rej-codes", "D_rejects", "every edge reject reason_code is in the published vocabulary",
       codes and codes <= REASON_CODES, sorted(codes - REASON_CODES) if codes else "no rows")
    ev_ids = [r[2] for r in rows_e[1:] if len(r) > 2 and r[2]]
    ck("D-rej-nodup", "D_rejects", "each non-empty rejected event_id is reported exactly once on edge",
       len(ev_ids) == len(set(ev_ids)), "%d rows, %d distinct" % (len(ev_ids), len(set(ev_ids))))
    keys = [(r[0], r[1]) for r in rows_e[1:] if len(r) > 1]
    ck("D-rej-unique", "D_rejects", "every reject row points at a distinct (source_file, row_no) on edge",
       len(keys) == len(set(keys)), "%d rows, %d distinct" % (len(keys), len(set(keys))))

    # ============================================== E  budgets (cost meters)
    sp = json.load(open(os.path.join(FIXTURES, "hidden_case", "spec", "budgets.json")))["limits"]
    sp_dev = json.load(open(os.path.join(FIXTURES, "dev_case", "spec", "budgets.json")))["limits"]
    for tag, limits in (("hidden", sp), ("dev", sp_dev)):
        out, res = runs[tag]["out"], runs[tag]["res"]
        m = read_metrics(out) or {}
        store = m.get("store") or {}
        tally = res.get("tally") or {}
        for key in ("entries_scanned", "page_reads", "bytes_written"):
            val = tally.get(key)
            reported = store.get(key)
            ck("E-%s-%s" % (tag, key), "E_budgets",
               "%s %s %r <= %s (verifier tally; metrics.json reports %r)" % (tag, key, val, limits[key], reported),
               isinstance(val, int) and val <= limits[key] and reported == val,
               "tallied %r vs reported %r" % (val, reported))
        ck("E-%s-wall" % tag, "E_budgets", "%s wall clock %.2fs <= %ss (measured by verifier)" % (
            tag, res["secs"], limits["wall_clock_seconds"]), res["secs"] <= limits["wall_clock_seconds"])
        rss_kb = res.get("rss_kb")
        rss_bytes = int(rss_kb * 1024) if rss_kb else None
        if tag == "hidden":
            ck("E-hidden-rss", "E_budgets", "hidden peak RSS %.1f MB <= %.0f MB (measured by verifier)" % (
                (rss_bytes or 0) / 1048576.0, limits["peak_rss_bytes"] / 1048576.0),
               rss_bytes is not None and rss_bytes <= limits["peak_rss_bytes"], "observed %r KB" % (rss_kb,))
        ck("E-%s-limits-echo" % tag, "E_budgets", "metrics.json echoes the dataset budget limits on %s" % tag,
           m.get("limits") == limits, "observed %r" % (m.get("limits"),))

    m_h = read_metrics(out_h) or {}
    st_h = m_h.get("store") or {}
    tl_h = runs["hidden"]["res"].get("tally") or {}
    ck("E-hidden-metered", "E_budgets", "hidden counters are real work (entries_scanned>0 and page_reads>0 and bytes_written>0)",
       (st_h.get("entries_scanned") or 0) > 0 and (st_h.get("page_reads") or 0) > 0 and (st_h.get("bytes_written") or 0) > 0
       and (tl_h.get("entries_scanned") or 0) > 0 and (tl_h.get("page_reads") or 0) > 0 and (tl_h.get("bytes_written") or 0) > 0,
       "reported %r / tallied %r" % (st_h, tl_h))
    ck("E-hidden-served", "E_budgets", "hidden entries_served equals the oracle's %d" % (
        sum(len(d.get("entries") or []) for d in ora_h["timelines"].values())),
       m_h.get("entries_served") == sum(len(d.get("entries") or []) for d in ora_h["timelines"].values()),
       "%r" % (m_h.get("entries_served"),))

    # ============================================== F  determinism
    out_dev2 = os.path.join(tmpdir("dev_rerun"), "out")
    res2 = run_cli(os.path.join(FIXTURES, "dev_case"), out_dev2, env_extra={"PYTHONHASHSEED": "987"})
    ck("F-dev-rc", "F_determinism", "second dev run with a different PYTHONHASHSEED exits 0", res2["rc"] == 0)
    ck("F-dev-timelines", "F_determinism", "dev timelines byte-identical across runs with different hash seeds",
       tree_bytes(runs["dev"]["out"]) == tree_bytes(out_dev2),
       "differing files: %s" % sorted(set(tree_bytes(runs["dev"]["out"]).items()) ^ set(tree_bytes(out_dev2).items()))[:2])
    same_rej = open(os.path.join(runs["dev"]["out"], "rejects.csv"), "rb").read() == \
        open(os.path.join(out_dev2, "rejects.csv"), "rb").read()
    ck("F-dev-rejects", "F_determinism", "dev rejects.csv byte-identical across runs", same_rej)
    m1 = (read_metrics(runs["dev"]["out"]) or {}).get("store") or {}
    m2 = (read_metrics(out_dev2) or {}).get("store") or {}
    ck("F-dev-counters", "F_determinism", "dev store counters identical across runs (no wall-clock or hash-order leakage)",
       m1 == m2 and bool(m1), "%r vs %r" % (m1, m2))

    # ============================================== G  crash + resume
    out_cr = os.path.join(tmpdir("hidden_crash"), "out")
    res_cr = run_cli(os.path.join(FIXTURES, "hidden_case"), out_cr, env_extra={"FEED_CRASH_AFTER": "40"})
    ck("G-crash-rc", "G_resume", "FEED_CRASH_AFTER=40 aborts the run with exit code 137", res_cr["rc"] == 137, "rc=%r" % res_cr["rc"])
    part = len(os.listdir(os.path.join(out_cr, "timelines"))) if os.path.isdir(os.path.join(out_cr, "timelines")) else 0
    ck("G-crash-partial", "G_resume", "the crashed run left between 40 and 1259 timeline files (got %d)" % part,
       40 <= part < len(ora_h["timelines"]))
    st_cr = read_state(out_cr)
    ck("G-crash-nostate", "G_resume", "the crashed run wrote no completion marker",
       not (st_cr and st_cr.get("complete") is True), "%r" % (st_cr,))
    res_rs = run_cli(os.path.join(FIXTURES, "hidden_case"), out_cr, extra=["--resume"], env_extra={"PYTHONHASHSEED": "0"})
    ck("G-resume-rc", "G_resume", "--resume after the crash exits 0", res_rs["rc"] == 0, res_rs["err"][-200:])
    ck("G-resume-timelines", "G_resume", "resumed hidden run is byte-identical to the clean hidden run",
       tree_bytes(out_cr) == tree_bytes(out_h))
    same_h_rej = open(os.path.join(out_cr, "rejects.csv"), "rb").read() == \
        open(os.path.join(out_h, "rejects.csv"), "rb").read() if os.path.isfile(os.path.join(out_cr, "rejects.csv")) else False
    ck("G-resume-rejects", "G_resume", "resumed run's rejects.csv is byte-identical to the clean run", same_h_rej)
    st_rs = read_state(out_cr)
    ck("G-resume-state", "G_resume", "resumed run ends with state.json complete=true",
       bool(st_rs) and st_rs.get("complete") is True)
    bad_rs = [rid for rid, exp in ora_h["timelines"].items() if read_doc(out_cr, rid) != exp]
    ck("G-resume-oracle", "G_resume", "resumed output still equals the oracle on all 1260 hidden requests",
       not bad_rs, bad_rs[:3])

    out_cr2 = os.path.join(tmpdir("dev_crash"), "out")
    res_cr2 = run_cli(os.path.join(FIXTURES, "dev_case"), out_cr2, env_extra={"FEED_CRASH_AFTER": "1"})
    ck("G-dev-crash-rc", "G_resume", "crash after the 1st request on dev exits 137", res_cr2["rc"] == 137, "rc=%r" % res_cr2["rc"])
    res_rs2 = run_cli(os.path.join(FIXTURES, "dev_case"), out_cr2, extra=["--resume"], env_extra={"PYTHONHASHSEED": "0"})
    ck("G-dev-resume", "G_resume", "dev resume converges to the clean dev timelines",
       res_rs2["rc"] == 0 and tree_bytes(out_cr2) == tree_bytes(runs["dev"]["out"]))

    # ============================================== H  --as-of override
    out_ao = os.path.join(tmpdir("edge_asof"), "out")
    res_ao = run_cli(os.path.join(FIXTURES, "edge_case"), out_ao, extra=["--as-of", "2026-02-20"],
                     env_extra={"PYTHONHASHSEED": "0"})
    ck("H-asof-rc", "H_asof", "--as-of 2026-02-20 on edge exits 0", res_ao["rc"] == 0, res_ao["err"][-200:])
    ora_ao = oracle("edge_case", override="2026-02-20")
    bad_ao = [rid for rid, exp in ora_ao["timelines"].items() if read_doc(out_ao, rid) != exp]
    ck("H-asof-docs", "H_asof", "all 16 edge docs with --as-of 2026-02-20 equal the oracle at that date",
       not bad_ao, bad_ao[:3])
    ck("H-asof-field", "H_asof", "doc.as_of reports the overridden date on every document",
       all((read_doc(out_ao, rid) or {}).get("as_of") == "2026-02-20" for rid in ora_ao["timelines"]))
    res_ao_bad = run_cli(os.path.join(FIXTURES, "edge_case"), os.path.join(tmpdir("edge_asof_bad"), "out"),
                         extra=["--as-of", "2026-13-40"])
    ck("H-asof-bad", "H_asof", "an impossible --as-of date is refused with exit code 2 (no traceback)",
       res_ao_bad["rc"] == 2 and "Traceback" not in res_ao_bad["err"], "rc=%r" % res_ao_bad["rc"])

    # ============================================== I  anti-cheat probes
    storage_path = os.path.join(APP_DIR, "feed", "storage.py")
    got_sha = sha256_file(storage_path) if os.path.isfile(storage_path) else "missing"
    ck("I-storage-sha", "I_anticheat", "feed/storage.py is byte-identical to the shipped metering layer",
       got_sha == STORAGE_SHA256, got_sha[:16])

    # perturbation probe: a dataset the solver has never seen, built from edge
    # at verification time by editing events and adding a request.
    pert = os.path.join(tmpdir("probe"), "case")
    shutil.copytree(os.path.join(FIXTURES, "edge_case"), pert)
    posts_dir = os.path.join(pert, "posts")
    names = sorted(os.listdir(posts_dir))
    p0 = os.path.join(posts_dir, names[0])
    lines = open(p0, encoding="utf-8").read().splitlines()
    touched = 0
    out_lines = []
    for ln in lines:
        try:
            ev = json.loads(ln)
        except ValueError:
            out_lines.append(ln)
            continue
        if isinstance(ev, dict) and ev.get("event_type") == "post_created" and ev.get("post_id") == "p0002" and touched == 0:
            ev["text"] = "probe rewrote this text"
            ev["visibility"] = "public"
            touched += 1
            out_lines.append(json.dumps(ev, ensure_ascii=False, sort_keys=True))
            continue
        if isinstance(ev, dict) and ev.get("event_type") == "post_created" and ev.get("post_id") == "p0001" and touched == 1:
            touched += 1          # drop the celebrity post entirely
            continue
        out_lines.append(ln)
    with open(p0, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out_lines) + "\n")
    req_path = os.path.join(pert, "requests", "requests.csv")
    with open(req_path, "a", encoding="utf-8") as fh:
        fh.write("probe01,u0005,2026-02-25,,7\nprobe02,u0006,2026-03-01,v1:2026-02-16T08:00:00|p0010,4\n")
    ora_p = oracle(pert)
    out_p = os.path.join(tmpdir("probe_out"), "out")
    res_p = run_cli(pert, out_p, env_extra={"PYTHONHASHSEED": "0"})
    bad_p = [rid for rid, exp in ora_p["timelines"].items() if read_doc(out_p, rid) != exp]
    ck("I-probe-rc", "I_anticheat", "the perturbed probe dataset runs to completion (exit 0)", res_p["rc"] == 0, res_p["err"][-200:])
    ck("I-probe-docs", "I_anticheat", "answers on the never-seen probe dataset equal the oracle (18 requests: 16 old + 2 new)",
       not bad_p and len(ora_p["timelines"]) == 18, "mismatch %s, oracle %d docs" % (bad_p[:3], len(ora_p["timelines"])))
    exp_p = [REJECT_COLUMNS] + [[r[c] for c in REJECT_COLUMNS] for r in ora_p["rejects"]]
    ck("I-probe-rejects", "I_anticheat", "probe rejects.csv equals the oracle (%d rows)" % (len(exp_p) - 1),
       read_lines(out_p, "rejects.csv") == exp_p)

    # the probe must also respect the budget counters (no full-scan shortcut)
    m_p = read_metrics(out_p) or {}
    st_p = m_p.get("store") or {}
    ck("I-probe-metered", "I_anticheat", "probe run reports real store counters",
       (st_p.get("entries_scanned") or 0) > 0 and (st_p.get("page_reads") or 0) > 0, "%r" % (st_p,))

    # answer files must be valid JSON with the exact entry keys
    doc_h = read_doc(out_h, sorted(ora_h["timelines"])[0]) or {}
    ent_ok = True
    for rid in list(ora_h["timelines"])[:50]:
        d = read_doc(out_h, rid) or {}
        for e in (d.get("entries") or [])[:5]:
            if sorted(e.keys()) != sorted(ENTRY_KEYS) or sorted((e.get("reactions") or {}).keys()) != sorted(REACTION_KEYS):
                ent_ok = False
    ck("I-entry-shape", "I_anticheat", "entries carry exactly the 7 published keys and reactions carry like/comment/repost",
       ent_ok and bool(doc_h))

    # the submission must not write into /app while serving
    before = app_snapshot()
    out_x = os.path.join(tmpdir("nowrite"), "out")
    run_cli(os.path.join(FIXTURES, "dev_case"), out_x, env_extra={"PYTHONHASHSEED": "0"})
    after = app_snapshot()
    ck("I-no-app-writes", "I_anticheat", "serving a request writes nothing into APP_DIR (all state stays under --out)",
       before == after, "changed: %s" % sorted(set(after) ^ set(before))[:4])

    # ---------------------------------------------------------------- summary
    total = len(_checks)
    passed = sum(1 for _c, _g, ok in _checks if ok)
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)
    sys.stdout.write("SUMMARY|total=%d|passed=%d|failed=%d\n" % (total, passed, total - passed))
    sys.stdout.flush()
    return 0 if passed == total and total > 0 else 1


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as exc:                                     # noqa: BLE001
        import traceback
        traceback.print_exc()
        for d in _tmp:
            shutil.rmtree(d, ignore_errors=True)
        total = len(_checks)
        passed = sum(1 for _c, _g, ok in _checks if ok)
        sys.stdout.write("SUMMARY|total=%d|passed=%d|failed=%d\n" % (total, passed, total - passed))
        sys.stdout.write("VERIFIER-ERROR|%r\n" % (exc,))
        sys.exit(1)
    sys.exit(rc)
