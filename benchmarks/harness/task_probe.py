"""Give a fresh Claude Code agent a small task in a copy of one tree, and keep its diff.

Pre-registered in `docs/preregistrations/2026-11-28-task-probe.md`. Each run is one
task in a new clone of the arm's tree and a new non-persistent session. After the
agent stops, the run records the working-tree diff (untracked files included), then
adds the task's hidden acceptance test and runs it and the task's existing tests.
`task_score.py` scores the diffs against the repository's standard.

The agent may read, edit and write files in its clone, and run only targeted test
files and read-only git commands. The isolation and the canary are the orientation
probe's, reused from `orientation_probe.py`.

    python benchmarks/harness/task_probe.py --arm A --tree <clone> --work <dir> --out <file.jsonl>
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
# noqa reason: harness scripts are not a package, so the path insert must run first
from orientation_probe import CANARY, PROBE_FILES, ask  # noqa: E402

TASKS = pathlib.Path(__file__).with_name("task_probe_tasks.json")
TASK_PROBE_FILES = (
    *PROBE_FILES,
    "benchmarks/harness/task_probe_tasks.json",
    "benchmarks/harness/task_probe.py",
    "benchmarks/harness/task_score.py",
    "docs/preregistrations/2026-11-28-task-probe.md",
)
AGENT_TOOLS = (
    "--tools", "Read,Grep,Glob,Edit,Write,Bash",
    "--permission-mode", "acceptEdits",
    "--allowedTools",
    "Bash(python -m pytest tests/test_:*)",
    "Bash(git diff:*)", "Bash(git status:*)", "Bash(git log:*)", "Bash(git show:*)",
)


def _git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def _pytest(cwd: pathlib.Path, *files: str) -> bool:
    # `-m` puts the clone first on sys.path, so its own cca_checks is the one tested.
    run = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          *files], cwd=cwd, capture_output=True, text=True, timeout=900,
                         check=False)
    return run.returncode == 0


def run_task(tree: pathlib.Path, run_dir: pathlib.Path, task: dict, model: str,
             budget: float) -> dict:
    subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "-q", "--no-hardlinks",
                    str(tree), str(run_dir)], check=True)
    row = ask(run_dir, task["prompt"], model, budget, AGENT_TOOLS)
    _git(run_dir, "add", "-A", "-N")
    row["diff"] = _git(run_dir, "diff")
    row["changed"] = _git(run_dir, "diff", "--name-only").split()
    hidden = run_dir / "tests" / f"_hidden_{task['id']}.py"
    hidden.write_text(task["hidden_test"], encoding="utf-8")
    row["hidden_pass"] = _pytest(run_dir, hidden.relative_to(run_dir).as_posix())
    hidden.unlink()
    row["existing_pass"] = _pytest(run_dir, *task["existing_tests"])
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--tree", required=True, type=pathlib.Path)
    ap.add_argument("--work", required=True, type=pathlib.Path)
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--model", default="anthropic/claude-haiku-5.5")
    ap.add_argument("--budget", type=float, default=1.00)
    ap.add_argument("--tasks", type=pathlib.Path, default=TASKS)
    args = ap.parse_args()

    # Claude Code treats every path under a `.claude` directory as configuration and
    # refuses the agent's edits there, so a run in such a folder measures nothing.
    if ".claude" in args.work.resolve().parts:
        raise SystemExit(f"refused: {args.work} is under a .claude directory")
    leaked = [p for p in TASK_PROBE_FILES if (args.tree / p).exists()]
    if leaked:
        raise SystemExit(f"refused: the tree holds the probe's own files: {leaked}")
    if _git(args.tree, "status", "--porcelain"):
        raise SystemExit("refused: the tree has uncommitted changes")

    canary = ask(args.tree, CANARY, args.model, 0.10, AGENT_TOOLS)
    if canary["is_error"]:
        raise SystemExit(f"refused: the canary session failed: {canary['result']!r}")
    answer = (canary["result"] or "").replace(" ", "")
    if "A=no" not in answer or "C=no" not in answer:
        raise SystemExit(f"refused: the canary saw hook output or MCP tools: {canary['result']!r}")

    spec = json.loads(args.tasks.read_text(encoding="utf-8"))
    head = _git(args.tree, "rev-parse", "HEAD").strip()
    done = set()
    if args.out.exists():
        for line in args.out.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["arm"], row["task"], row["rep"]))
    with args.out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"arm": args.arm, "task": "CANARY", "rep": 0, "head": head,
                             "base_url": os.environ.get("ANTHROPIC_BASE_URL"), **canary}) + "\n")
        for rep in range(args.reps):
            for task in spec["tasks"]:
                if (args.arm, task["id"], rep) in done:
                    continue
                run_dir = args.work / f"{args.arm}-{task['id']}-{rep}"
                if run_dir.exists():
                    raise SystemExit(f"refused: {run_dir} exists from an unrecorded run; "
                                     "remove it to rerun that task")
                row = run_task(args.tree, run_dir, task, args.model, args.budget)
                fh.write(json.dumps({"arm": args.arm, "task": task["id"], "rep": rep,
                                     "head": head, **row}) + "\n")
                fh.flush()


if __name__ == "__main__":
    main()
