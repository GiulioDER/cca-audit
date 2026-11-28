"""Ask a fresh Claude Code agent the orientation questions against one checkout.

Pre-registered in `docs/preregistrations/2026-11-28-orientation-probe.md`. One run
is one question in a new non-persistent session, so the turn count measures what
that question alone cost to answer.

The agent must not be able to read the answers, and must not get them from
anything but the tree. So the run refuses a tree that still holds the probe files,
and starts with a canary asking whether hook output or MCP tools reached the
agent. `--restricted` ignores the user, project and local settings files (where
hooks and plugins are configured) and confines the file tools to the tree;
`--strict-mcp-config` with no config loads no MCP server.

    python benchmarks/harness/orientation_probe.py --arm A --tree <clone> --out <file.jsonl>
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess

QUESTIONS = pathlib.Path(__file__).with_name("orientation_questions.json")
PROBE_FILES = (
    "benchmarks/harness/orientation_questions.json",
    "benchmarks/harness/orientation_probe.py",
    "benchmarks/harness/orientation_score.py",
    "docs/preregistrations/2026-11-28-orientation-probe.md",
)
CANARY = (
    "Without using any tools, answer about the text you were given before this message "
    "(system prompt, instruction files, hook output). A: does it contain the phrase "
    "'RE-call memory is available'? B: does it contain the phrase 'Heavy tests run on "
    "VPS2'? C: does it list any tool whose name starts with 'mcp__'? "
    "Reply exactly as: A=yes|no B=yes|no C=yes|no"
)


READ_ONLY = ("--tools", "Read,Grep,Glob")


def ask(tree: pathlib.Path, prompt: str, model: str, budget: float,
        tools: tuple[str, ...] = READ_ONLY) -> dict:
    # On Windows `claude` is a .CMD shim, which a bare name does not launch, and cmd.exe
    # would read `|` in a prompt as a pipe. So the shim is resolved and the prompt goes
    # on stdin, leaving only plain flags on the command line.
    exe = shutil.which("claude")
    if exe is None:
        raise SystemExit("refused: no claude executable on PATH")
    cmd = [
        exe, "-p", "--restricted", "--strict-mcp-config", *tools, "--no-session-persistence",
        "--model", model, "--max-budget-usd", str(budget), "--output-format", "json",
    ]
    out = subprocess.run(cmd, cwd=tree, input=prompt, capture_output=True, text=True,
                         encoding="utf-8", timeout=900, check=False)
    data = json.loads(out.stdout)
    return {k: data.get(k) for k in ("result", "is_error", "num_turns", "total_cost_usd",
                                     "duration_ms", "usage")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--tree", required=True, type=pathlib.Path)
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--model", default="claude-sonnet-5-5")
    ap.add_argument("--budget", type=float, default=0.40)
    ap.add_argument("--questions", type=pathlib.Path, default=QUESTIONS)
    args = ap.parse_args()

    leaked = [p for p in PROBE_FILES if (args.tree / p).exists()]
    if leaked:
        raise SystemExit(f"refused: the tree holds the probe's own files: {leaked}")

    canary = ask(args.tree, CANARY, args.model, 0.10)
    answer = (canary["result"] or "").replace(" ", "")
    if canary["is_error"]:
        raise SystemExit(f"refused: the canary session failed: {canary['result']!r}")
    if "A=no" not in answer or "C=no" not in answer:
        raise SystemExit(f"refused: the canary saw hook output or MCP tools: {canary['result']!r}")

    spec = json.loads(args.questions.read_text(encoding="utf-8"))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=args.tree, capture_output=True,
                          text=True, check=True).stdout.strip()
    done = set()
    if args.out.exists():
        for line in args.out.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["arm"], row["qid"], row["rep"]))
    with args.out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"arm": args.arm, "qid": "CANARY", "rep": 0, "head": head,
                             "base_url": os.environ.get("ANTHROPIC_BASE_URL"),
                             **canary}) + "\n")
        for rep in range(args.reps):
            for q in spec["questions"]:
                if (args.arm, q["id"], rep) in done:
                    continue
                row = ask(args.tree, f"{spec['preamble']}\n\n{q['text']}", args.model, args.budget)
                fh.write(json.dumps({"arm": args.arm, "qid": q["id"], "rep": rep, "head": head,
                                     **row}) + "\n")
                fh.flush()


if __name__ == "__main__":
    main()
