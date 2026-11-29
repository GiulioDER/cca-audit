"""Score orientation probe runs: correct answers, stale sources, turns and cost by arm.

Pre-registered in `docs/preregistrations/2026-11-28-orientation-probe.md`.

An answer is correct when its text contains every `all_of` string of its question,
compared case-insensitively with backslashes read as slashes. A source is stale when
the path the agent cited in its SOURCES line is not a tracked file or directory of
the tree that arm ran against: the agent relied on something that is not there.

    python benchmarks/harness/orientation_score.py runs.jsonl --tree A=<clone> --tree B=<clone>
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import statistics
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
# noqa reason: harness scripts are not a package, so the path insert must run first
from interval import Arm, newcombe_difference, wilson  # noqa: E402

QUESTIONS = pathlib.Path(__file__).with_name("orientation_questions.json")


def _norm(text: str) -> str:
    return text.replace("\\", "/").lower()


def tracked(tree: pathlib.Path) -> set[str]:
    files = subprocess.run(["git", "ls-files"], cwd=tree, capture_output=True, text=True,
                           check=True).stdout.split()
    paths = set(files)
    for f in files:
        parts = f.split("/")
        paths.update("/".join(parts[:i]) for i in range(1, len(parts)))
    return paths


def sources(answer: str) -> list[str]:
    lines = [ln for ln in answer.splitlines() if ln.strip().upper().startswith("SOURCES:")]
    if not lines:
        return []
    out = []
    for raw in lines[-1].split(":", 1)[1].split(","):
        p = raw.strip().strip("`'\"").replace("\\", "/").removeprefix("./").rstrip("/")
        p = re.sub(r"(:\d+)+(-\d+)?$", "", p)
        if p:
            out.append(p)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=pathlib.Path)
    ap.add_argument("--tree", action="append", required=True, help="ARM=PATH")
    ap.add_argument("--questions", type=pathlib.Path, default=QUESTIONS)
    args = ap.parse_args()

    trees = {k: tracked(pathlib.Path(v)) for k, v in (t.split("=", 1) for t in args.tree)}
    spec = json.loads(args.questions.read_text("utf-8"))
    keys = {q["id"]: q["all_of"] for q in spec["questions"]}
    by_arm = collections.defaultdict(list)
    for line in args.runs.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["qid"] in keys:
            by_arm[row["arm"]].append(row)

    summary = {}
    for arm, rows in sorted(by_arm.items()):
        correct = stale = 0
        per_q = collections.defaultdict(list)
        for r in rows:
            text = _norm(r["result"] or "")
            ok = not r["is_error"] and all(_norm(k) in text for k in keys[r["qid"]])
            bad = [p for p in sources(r["result"] or "") if p not in trees[arm]]
            correct += ok
            stale += bool(bad)
            per_q[r["qid"]].append(ok)
        n = len(rows)
        summary[arm] = Arm(arm, correct, n)
        lo, hi = wilson(correct, n)
        print(f"{arm}: correct {correct}/{n} ({correct / n:.0%}, 95% CI {lo:.0%} to {hi:.0%}); "
              f"answers citing a missing path {stale}/{n}; "
              f"median turns {statistics.median(r['num_turns'] or 0 for r in rows)}; "
              f"mean cost ${statistics.fmean(r['total_cost_usd'] or 0 for r in rows):.3f}")
        print("   per question correct: " + ", ".join(
            f"{q} {sum(v)}/{len(v)}" for q, v in sorted(per_q.items())))
    if {"A", "B"} <= summary.keys():
        lo, hi = newcombe_difference(summary["B"], summary["A"])
        print(f"B minus A, correct rate: 95% CI {lo:+.0%} to {hi:+.0%}")


if __name__ == "__main__":
    main()
