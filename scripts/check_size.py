"""Hold every module, function and complexity count to a limit, so that a split cannot grow back.

The files measured are the Python files under `cca_checks/` and `scripts/`, test files excluded.
`scripts/size_baseline.json` holds the three limits and the items that were over one of them when
the check was added (2026-12-29):

- module: its lines.
- function: its own lines, from `def` to its last line, minus the functions defined inside it.
  Decorators are not counted.
- complexity: what ruff's C901 counts, read from ruff itself. A `noqa` marker does not hide it.

An item in the baseline may not grow. Any other item, a renamed or moved one included, meets the
limit. An entry that no longer matches the tree fails until `--lower` rewrites it, so the room a
split made cannot be used up again unseen. `--lower` never raises or adds an entry: a rise is an
edit by hand, and `--against` refuses it in a pull request unless the owner approves.
`tests/test_code_size.py` runs the check in CI. It does not need git; `--against` does.

    python scripts/check_size.py                 # check the tree against the baseline
    python scripts/check_size.py --lower         # lower or remove the entries that fell
    python scripts/check_size.py --against REV   # refuse a baseline higher than the one at REV

A function is keyed `<path>::<qualified name>`. A second one with the same name in a file (a
property setter, a conditional definition) gets `[2]`, in source order.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "scripts/size_baseline.json"
MEASURED = ("cca_checks", "scripts")

# Per measure: what its count is called in a message, and what brings the count down.
MEASURES = {
    "module": ("lines", "move code into another module"),
    "function": ("own lines", "move part of it into another function"),
    "complexity": ("complexity", "move some of its branches into another function"),
}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
C901_COUNT = re.compile(r"\((\d+) > 0\)")

Counts = dict[str, dict[str, int]]


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return "tests" in parts[:-1] or parts[-1].startswith("test_") or parts[-1] == "conftest.py"


def measured_files(root: Path) -> list[str]:
    found = (f.relative_to(root).as_posix() for top in MEASURED for f in (root / top).rglob("*.py"))
    return sorted(path for path in found if not is_test_file(path))


def _outermost(node: ast.AST) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """The functions under `node` that are not inside another function under it."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, FUNCTIONS):
            yield child
        else:
            yield from _outermost(child)


def _span(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    assert node.end_lineno is not None
    return node.end_lineno - node.lineno + 1


def _functions(node: ast.AST, prefix: str = "") -> Iterator[tuple[str, int, int]]:
    """(qualified name, line of its `def`, own lines) for every function, in source order."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, FUNCTIONS):
            own = _span(child) - sum(_span(inner) for inner in _outermost(child))
            yield prefix + child.name, child.lineno, own
        if isinstance(child, (*FUNCTIONS, ast.ClassDef)):
            yield from _functions(child, f"{prefix}{child.name}.")
        else:
            yield from _functions(child, prefix)


def _complexities(root: Path, files: list[str]) -> Iterator[tuple[str, int, int]]:
    """(path, line of the `def`, complexity) for every function, as ruff counts it."""
    run = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache", "--ignore-noqa",
         "--select", "C901", "--config", "lint.mccabe.max-complexity=0",
         "--output-format", "json", "--exit-zero", "--", *files],
        cwd=root, capture_output=True, text=True, encoding="utf-8")
    if run.returncode != 0:
        raise SystemExit(f"ruff could not count complexity (pip install -e '.[dev]'): {run.stderr}")
    for item in json.loads(run.stdout):
        count = C901_COUNT.search(item["message"])
        if item["code"] != "C901" or count is None:
            raise SystemExit(f"ruff reported something other than a complexity: {item}")
        path = Path(item["filename"]).relative_to(root).as_posix()
        yield path, item["location"]["row"], int(count[1])


def measure(root: Path) -> Counts:
    """Every count in the tree, over the limit or not."""
    files = measured_files(root)
    if not files:
        raise SystemExit(f"no Python file to measure under {root}")
    counts: Counts = {name: {} for name in MEASURES}
    key_at: dict[tuple[str, int], str] = {}
    for path in files:
        # Reading in text mode turns every line ending into "\n". `splitlines` would also split
        # at a Unicode separator inside a string, which neither ruff nor an editor counts.
        text = (root / path).read_text(encoding="utf-8")
        counts["module"][path] = text.count("\n") + (text != "" and not text.endswith("\n"))
        seen: dict[str, int] = {}
        for name, line, own in _functions(ast.parse(text, filename=path)):
            seen[name] = seen.get(name, 0) + 1
            key = f"{path}::{name}" + (f"[{seen[name]}]" if seen[name] > 1 else "")
            counts["function"][key] = own
            key_at[path, line] = key
    for path, line, complexity in _complexities(root, files):
        counts["complexity"][key_at[path, line]] = complexity
    return counts


def failures(counts: Counts, baseline: Counts) -> list[str]:
    """One line for each item over what it is allowed and each entry that is out of date."""
    out = []
    for name, (unit, fix) in MEASURES.items():
        limit, recorded = baseline["limits"][name], baseline[name]
        for key, count in counts[name].items():
            if count > max(limit, recorded.get(key, 0)):
                held = f", recorded at {recorded[key]}" if key in recorded else ""
                out.append(f"{key}: {unit} {count}, limit {limit}{held}; {fix}")
        for key, record in recorded.items():
            count = counts[name].get(key)
            if count is None:
                out.append(f"{key}: {unit} recorded at {record}, but it is not in the tree; "
                           "remove the entry with --lower")
            elif count < record or count <= limit:
                out.append(f"{key}: {unit} {count}, limit {limit}, recorded at {record}; "
                           "bring the entry down with --lower")
    return out


def lowered(counts: Counts, baseline: Counts) -> Counts:
    """`baseline` with each entry brought down to the tree; nothing raised, nothing added."""
    out: Counts = {"limits": baseline["limits"]}
    for name in MEASURES:
        limit, now = baseline["limits"][name], counts[name]
        kept = {key: min(record, now.get(key, 0)) for key, record in baseline[name].items()}
        out[name] = {key: n for key, n in sorted(kept.items()) if n > limit}
    return out


def rises(before: Counts, after: Counts) -> list[str]:
    """One line for each limit or entry of `after` that is new or higher than in `before`."""
    return [
        f"{section}: {key}: {before[section].get(key, 'no entry')} -> {count}"
        for section in ("limits", *MEASURES)
        for key, count in sorted(after[section].items())
        if count > before[section].get(key, 0)
    ]


def baseline_at(root: Path, revision: str) -> Counts:
    shown = subprocess.run(["git", "show", f"{revision}:{BASELINE}"], cwd=root,
                           capture_output=True, text=True, encoding="utf-8")
    if shown.returncode != 0:
        # An unreadable revision must not read as "nothing rose".
        raise SystemExit(f"cannot read {BASELINE} at {revision}: {shown.stderr.strip()}")
    return json.loads(shown.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--lower", action="store_true", help="lower or remove the entries that fell")
    mode.add_argument("--against", metavar="REV", help="refuse a baseline higher than REV's")
    args = parser.parse_args()
    root = args.root.resolve()
    baseline = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    if args.against is not None:
        failed = rises(baseline_at(root, args.against), baseline)
        fix = "shrink the code instead; only the owner may approve a rise, by a label"
    else:
        counts = measure(root)
        if args.lower:
            baseline = lowered(counts, baseline)
            text = json.dumps(baseline, indent=1) + "\n"
            (root / BASELINE).write_text(text, encoding="utf-8", newline="\n")
        failed = failures(counts, baseline)
        fix = f"limits and records are in {BASELINE}"
    for line in failed:
        print(f"FAIL {line}")
    if failed:
        raise SystemExit(f"{len(failed)} size failure(s): {fix}")
    if args.against is not None:
        print(f"no limit or entry rose since {args.against}")
        return
    held = ", ".join(f"{len(baseline[name])} {name}" for name in MEASURES)
    print(f"sizes hold; entries recorded over a limit: {held}")


if __name__ == "__main__":
    main()
