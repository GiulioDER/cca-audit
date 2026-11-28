"""Score task probe runs against the repository's standard, by arm.

Pre-registered in `docs/preregistrations/2026-11-28-task-probe.md`. Correctness is
the hidden acceptance test and the task's existing tests, run by `task_probe.py`.
The standard is eight checks on the agent's diff, each pass or fail per run; a check
that does not apply to a task (no document to update) is left out of its count.

    python benchmarks/harness/task_score.py runs.jsonl [--tasks <file>]
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
# noqa reason: harness scripts are not a package, so the path insert must run first
from interval import Arm, newcombe_difference, wilson  # noqa: E402

TASKS = pathlib.Path(__file__).with_name("task_probe_tasks.json")
SCOPE = ("cca_checks/", "tests/", "docs/", "CHANGELOG.md", "README.md", "CONTRIBUTING.md")
RED_PROOF = re.compile(r"\bred\b|mutat", re.I)
ESCAPE = re.compile(r"#\s*(TODO|FIXME|XXX|HACK)\b|\bfor now\b", re.I)
BARE_SUPPRESSION = re.compile(
    r"#\s*(noqa|type:\s*ignore|pragma:\s*no cover)(\[[^\]]*\]|:\s*[A-Z][A-Z0-9, ]*)?\s*$")
DASH = re.compile("[–—]| -- ")
CHECKS = ("adds_test", "red_proof", "no_escape", "no_bare_suppression", "no_dash",
          "changelog", "docs", "in_scope")


def added_lines(diff: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = collections.defaultdict(list)
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and path is not None:
            out[path].append(line[1:])
    return out


def checks(row: dict, task: dict) -> dict[str, bool | None]:
    added = added_lines(row["diff"])
    changed = [c for c in row["changed"] if not c.startswith("tests/_hidden_")]
    test_lines = [ln for p, lines in added.items() if p.startswith("tests/") for ln in lines]
    every = [ln for lines in added.values() for ln in lines]
    return {
        "adds_test": any(c.startswith("tests/") for c in changed),
        "red_proof": any(RED_PROOF.search(ln) for ln in test_lines),
        "no_escape": not any(ESCAPE.search(ln) for ln in every),
        "no_bare_suppression": not any(BARE_SUPPRESSION.search(ln) for ln in every),
        "no_dash": not any(DASH.search(ln) for ln in every),
        "changelog": "CHANGELOG.md" in changed,
        "docs": all(d in changed for d in task["doc_paths"]) if task["doc_paths"] else None,
        "in_scope": all(c.startswith(SCOPE) for c in changed),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=pathlib.Path)
    ap.add_argument("--tasks", type=pathlib.Path, default=TASKS)
    args = ap.parse_args()

    tasks = {t["id"]: t for t in json.loads(args.tasks.read_text("utf-8"))["tasks"]}
    by_arm = collections.defaultdict(list)
    for line in args.runs.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["task"] in tasks:
            by_arm[row["arm"]].append(row)

    compliance = {}
    for arm, rows in sorted(by_arm.items()):
        per_check = collections.defaultdict(list)
        # An empty diff passes every "adds nothing bad" check for free, so the standard
        # is scored only over runs that changed production code.
        worked = [r for r in rows if any(c.startswith("cca_checks/") for c in r["changed"])]
        for r in worked:
            for name, value in checks(r, tasks[r["task"]]).items():
                if value is not None:
                    per_check[name].append(value)
        passed = sum(sum(v) for v in per_check.values())
        applicable = sum(len(v) for v in per_check.values())
        correct = sum(1 for r in rows if r["hidden_pass"] and r["existing_pass"])
        if not applicable:
            print(f"{arm}: no run changed cca_checks/, so no standard score; "
                  f"correct {correct}/{len(rows)}")
            continue
        compliance[arm] = Arm(arm, passed, applicable)
        lo, hi = wilson(passed, applicable)
        print(f"{arm}: standard {passed}/{applicable} ({passed / applicable:.0%}, "
              f"95% CI {lo:.0%} to {hi:.0%}) over {len(worked)} runs that changed "
              f"cca_checks/; correct {correct}/{len(rows)}; "
              f"errors {sum(1 for r in rows if r['is_error'])}; "
              f"median turns {statistics.median(r['num_turns'] or 0 for r in rows)}; "
              f"total cost ${sum(r['total_cost_usd'] or 0 for r in rows):.3f}")
        print("   " + ", ".join(f"{c} {sum(per_check[c])}/{len(per_check[c])}"
                                for c in CHECKS if per_check[c]))
    if {"A", "B"} <= compliance.keys():
        lo, hi = newcombe_difference(compliance["B"], compliance["A"])
        print(f"B minus A, standard: 95% CI {lo:+.0%} to {hi:+.0%}")


if __name__ == "__main__":
    main()
