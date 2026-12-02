"""Re-run a case's checker against a saved results/tasks/<case>/<run>/task.json and append a `recheck` line
to summary.jsonl (use when a checker failed for a local reason, e.g. DNS, or the checker was fixed).
Usage: python -m tasks.recheck <case> [<run_id>]   (default: latest run)"""
import json
import sys

from . import run as R


def main():
    case_id = sys.argv[1]
    d = R.RESULTS / case_id
    runs = sorted(p.name for p in d.iterdir() if p.is_dir())
    run_id = sys.argv[2] if len(sys.argv) > 2 else runs[-1]
    run_dir = d / run_id
    task = json.loads((run_dir / "task.json").read_text())
    defaults, cases, by_id = R.load_suite()
    rc = R.resolve(by_id[case_id], by_id)
    res = R.run_check(rc, task, run_dir)
    R.Log().summary({"kind": "recheck", "case": case_id, "run_id": run_id, "task_id": task["id"], "checker": res})
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str)[:1500])


if __name__ == "__main__":
    main()
