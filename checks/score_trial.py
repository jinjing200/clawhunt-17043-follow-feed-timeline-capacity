#!/usr/bin/env python3
"""给盲测试做产物打分并写 score.json（与 checks/runs/trial_20261231_r*/score.json 同格式）。

用法：
    python3 checks/score_trial.py --app checks/trial_app_r3/app --out checks/runs/trial_20261231_r3
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    app = os.path.abspath(args.app)
    work = tempfile.mkdtemp(prefix="score17043_")
    try:
        res = verify.run_verifier(app, work)
        rj = os.path.join(work, "logs", "reward.json")
        full = json.load(open(rj, encoding="utf-8")) if os.path.isfile(rj) else {}
    finally:
        shutil.rmtree(work, ignore_errors=True)

    doc = {
        "app": app,
        "checks_failed": res.get("checks_failed"),
        "checks_passed": res.get("checks_passed"),
        "checks_total": res.get("checks_total"),
        "exit_code": res.get("rc"),
        "failed_check_ids": full.get("failed_check_ids") or [],
        "groups": res.get("groups"),
        "rc": 0,
        "reward": res.get("reward"),
        "seconds": res.get("seconds"),
        "task": "17043-social-feed-fanout-capacity",
    }
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "score.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    print("score:", doc["checks_passed"], "/", doc["checks_total"], "reward", doc["reward"],
          "failed", doc["checks_failed"], "in", doc["seconds"], "s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
