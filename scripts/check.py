"""Run every fast gate: no network, no full test suite. CI's `checks` job runs this file.

    pip install -e ".[dev]"
    python scripts/check.py

Each gate is reported by name. One whose tool is not installed is NOT RUN, which fails the
command as a failure does.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def _zizmor() -> str | None:
    """zizmor is a binary without a Python module; look beside this interpreter first."""
    beside = str(Path(PY).parent)
    return shutil.which("zizmor", path=os.pathsep.join([beside, os.environ.get("PATH", "")]))


def gates(root: Path) -> list[tuple[str, str | None, list[str | None]]]:
    """Each gate's name, the module it needs if any, and its command."""
    found: list[tuple[str, str | None, list[str | None]]] = [
        ("lint", "ruff", [PY, "-m", "ruff", "check", "cca_checks", "tests"]),
        ("types", "pyright", [PY, "-m", "pyright"]),
        ("documents", None, [PY, "scripts/check_docs.py"]),
        ("dead code", "vulture", [PY, "scripts/check_dead_code.py"]),
        ("dependencies", "deptry", [PY, "-m", "deptry", "cca_checks"]),
        ("workflows", None, [_zizmor(), "--offline", "--no-progress", ".github/workflows"]),
    ]
    for name in ("layers", "size"):
        script = f"scripts/check_{name}.py"
        if (root / script).is_file():
            found.append((name, None, [PY, script]))
    return found


def start(module: str | None, command: list[str | None], root: Path) -> subprocess.Popen | None:
    """The running gate, or None when its tool is not installed."""
    if command[0] is None or (module and importlib.util.find_spec(module) is None):
        return None
    return subprocess.Popen([c for c in command if c is not None], cwd=root,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def run(gate_list: list[tuple[str, str | None, list[str | None]]], root: Path) -> int:
    running = [(name, start(module, command, root)) for name, module, command in gate_list]
    results = []
    for name, process in running:
        if process is None:
            results.append((name, "NOT RUN (its tool is not installed)"))
            continue
        output = process.communicate()[0].decode("utf-8", "replace").strip()
        results.append((name, "pass" if process.returncode == 0 else "FAIL"))
        if process.returncode != 0:
            print(f"--- {name}\n{output}\n".encode("ascii", "backslashreplace").decode())
    for name, result in results:
        print(f"{name:<14}{result}")
    return 0 if all(result == "pass" for _, result in results) else 1


if __name__ == "__main__":
    sys.exit(run(gates(ROOT), ROOT))
