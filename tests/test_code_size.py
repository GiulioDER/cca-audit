"""`scripts/check_size.py` holds modules, functions and complexity to their limits.

Red proof, 2026-12-29, each change made in a scratch copy of the tree.

Planted in the tree, `test_this_tree_meets_the_size_limits` failed on `== []`, listing:
- a line added to `cca_checks/pipeline_state.py`: `lines 2171, limit 1000, recorded at 2170`.
- an 81 line function added to `cca_checks/claim.py`: `own lines 81, limit 80`.
- a function with 15 `if` added there: `complexity 16, limit 15`.
- the record of `pipeline_state.py` set to 2171: `lines 2170, limit 1000, recorded at 2171`.

Mutations of `scripts/check_size.py`:
- `failures` made to pass any recorded item: `test_a_recorded_module_may_not_grow` got `[]`.
- `_functions` made to count the whole span:
  `test_a_new_function_meets_the_limit_on_its_own_lines` got `outer: own lines 17` as well.
- `--ignore-noqa` removed:
  `test_a_new_function_meets_the_complexity_limit_despite_a_noqa` got `[]`.
- `failures` made to skip an entry above the tree's count:
  `test_an_entry_that_no_longer_matches_the_tree_fails_until_it_is_lowered` missed two lines.
- `lowered` made to take the tree's count: `test_lower_neither_raises_nor_adds_an_entry` failed
  on `2 size failure(s)`, which was 1.
- `measured_files` made to keep test files: `test_test_files_are_exempt` got three more paths.
- `rises` made to skip recorded keys, new keys and the limits in turn:
  `test_against_refuses_a_baseline_that_rose` printed `no limit or entry rose since HEAD` for
  the raised, the added and the limit case.
- `baseline_at` made to fall back to the tree's own baseline:
  `test_against_refuses_a_revision_it_cannot_read` failed on `returncode == 1`, which was 0.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "check_size.py"
_LIMITS = {"module": 100, "function": 10, "complexity": 3}


def _check_size():
    """Import `scripts/check_size.py` by path; `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location("_check_size", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _baseline(**sections) -> dict:
    return {"limits": _LIMITS, "module": {}, "function": {}, "complexity": {}, **sections}


def _function(name: str, lines: int) -> str:
    return f"def {name}():\n" + "    x = 1\n" * (lines - 1)


def _tree(tmp_path: Path, files: dict[str, str], baseline: dict) -> Path:
    written = {**files, "scripts/size_baseline.json": json.dumps(baseline)}
    for rel, text in written.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def _failures(tmp_path: Path, files: dict[str, str], baseline: dict) -> list[str]:
    module = _check_size()
    return module.failures(module.measure(_tree(tmp_path, files, baseline).resolve()), baseline)


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(_SCRIPT), "--root", str(root), *args],
                          capture_output=True, text=True, encoding="utf-8")


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    *args], check=True, capture_output=True)


def test_this_tree_meets_the_size_limits():
    module = _check_size()
    baseline = json.loads((_ROOT / module.BASELINE).read_text(encoding="utf-8"))
    assert module.failures(module.measure(_ROOT), baseline) == []


def test_a_recorded_module_may_not_grow(tmp_path):
    files = {"cca_checks/big.py": "x = 1\n" * 121, "cca_checks/held.py": "x = 1\n" * 130}
    recorded = _baseline(module={"cca_checks/big.py": 120, "cca_checks/held.py": 130})
    assert _failures(tmp_path, files, recorded) == [
        "cca_checks/big.py: lines 121, limit 100, recorded at 120; "
        "move code into another module"]


def test_a_new_function_meets_the_limit_on_its_own_lines(tmp_path):
    """`outer` spans 17 lines, 8 of them in `inner`, so only `long` is over 10."""
    inner = "".join(f"    {line}\n" for line in _function("inner", 8).splitlines())
    files = {"cca_checks/a.py": _function("long", 11) + _function("exact", 10)
             + _function("outer", 9) + inner}
    assert _failures(tmp_path, files, _baseline()) == [
        "cca_checks/a.py::long: own lines 11, limit 10; move part of it into another function"]


def test_a_new_function_meets_the_complexity_limit_despite_a_noqa(tmp_path):
    branchy = "def {}(a):  # noqa: C901\n" + "    if a: pass\n" * 3
    files = {"scripts/a.py": "class C:\n    pass\n" + branchy.format("tangled")
             + branchy.format("exact").replace("    if a: pass\n", "", 1)}
    assert _failures(tmp_path, files, _baseline()) == [
        "scripts/a.py::tangled: complexity 4, limit 3; "
        "move some of its branches into another function"]


def test_an_entry_that_no_longer_matches_the_tree_fails_until_it_is_lowered(tmp_path):
    files = {"cca_checks/fell.py": "x = 1\n" * 110, "cca_checks/split.py": "x = 1\n" * 100}
    recorded = _baseline(module={"cca_checks/fell.py": 120, "cca_checks/split.py": 150},
                         function={"cca_checks/gone.py::f": 40})
    assert _failures(tmp_path, files, recorded) == [
        "cca_checks/fell.py: lines 110, limit 100, recorded at 120; "
        "bring the entry down with --lower",
        "cca_checks/split.py: lines 100, limit 100, recorded at 150; "
        "bring the entry down with --lower",
        "cca_checks/gone.py::f: own lines recorded at 40, but it is not in the tree; "
        "remove the entry with --lower"]
    assert _run(tmp_path, "--lower").returncode == 0
    written = json.loads((tmp_path / "scripts/size_baseline.json").read_text(encoding="utf-8"))
    assert written == _baseline(module={"cca_checks/fell.py": 110})


def test_lower_neither_raises_nor_adds_an_entry(tmp_path):
    files = {"cca_checks/grew.py": "x = 1\n" * 130, "cca_checks/new.py": "x = 1\n" * 140}
    recorded = _baseline(module={"cca_checks/grew.py": 120})
    run = _run(_tree(tmp_path, files, recorded), "--lower")
    assert run.returncode == 1 and "2 size failure(s)" in run.stderr
    assert json.loads((tmp_path / "scripts/size_baseline.json").read_text()) == recorded


def test_test_files_are_exempt(tmp_path):
    long = "x = 1\n" * 101
    files = {"cca_checks/tools/test_a.py": long, "cca_checks/conftest.py": long,
             "cca_checks/tests/helper.py": long, "cca_checks/qwen_tests.py": long}
    assert [line.split(":")[0] for line in _failures(tmp_path, files, _baseline())] == [
        "cca_checks/qwen_tests.py"]


@pytest.mark.parametrize("after, refused", [
    (_baseline(module={"cca_checks/a.py": 119}), None),
    (_baseline(module={"cca_checks/a.py": 121}), "module: cca_checks/a.py: 120 -> 121"),
    (_baseline(module={"cca_checks/a.py": 120}, function={"cca_checks/a.py::f": 11}),
     "function: cca_checks/a.py::f: no entry -> 11"),
    (_baseline(limits={**_LIMITS, "module": 200}), "limits: module: 100 -> 200"),
], ids=["lowered", "raised", "added", "limit"])
def test_against_refuses_a_baseline_that_rose(tmp_path, after, refused):
    root = _tree(tmp_path, {}, _baseline(module={"cca_checks/a.py": 120}))
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _tree(root, {}, after)
    run = _run(root, "--against", "HEAD")
    assert run.stdout.splitlines() == [
        f"FAIL {refused}" if refused else "no limit or entry rose since HEAD"]
    assert run.returncode == (1 if refused else 0)


def test_against_refuses_a_revision_it_cannot_read(tmp_path):
    root = _tree(tmp_path, {}, _baseline())
    _git(root, "init", "-q")
    run = _run(root, "--against", "HEAD")
    assert run.returncode == 1 and "cannot read scripts/size_baseline.json at HEAD" in run.stderr
