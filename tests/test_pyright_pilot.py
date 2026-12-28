"""Exercise the pilot entry points using temporary Git trees."""

import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import write_output
from test_fix_runs import closed_audit, git, start_fix

from cca_checks import pipeline_state as ps
from cca_checks import toolpath
from cca_checks.__main__ import main
from cca_checks.toolpath import tool_unavailable_reason


@pytest.fixture(scope="module")
def pyright_available():
    reason = tool_unavailable_reason("pyright")
    if reason:
        pytest.skip(reason)


def _result(capsys, argv):
    assert main(argv) == 0
    return json.loads(capsys.readouterr().out)


def _put(repo, name, source):
    (repo / name).write_text(source, encoding="utf-8")


def _commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fixture baseline")


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
def test_windows_batch_launcher_reports_unavailable(git_repo, capsys, monkeypatch):
    """At 0b3fe19 the complete receipt failed the unavailable assertion."""
    from cca_checks import pyright_pilot

    repo = git_repo
    _put(repo, "app.py", "x = 2\n")
    monkeypatch.setattr(toolpath, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(pyright_pilot, "resolve_tool",
                        lambda *_: str(repo.parent / "pyright.CmD"))
    scan = Mock(return_value={
        "files": ["app.py"], "version": "fixture", "diagnostics": [], "gaps": {},
    })
    monkeypatch.setattr(pyright_pilot, "_scan", scan)

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(repo), "--pyright-file", "app.py"])

    summary = opened["pyright_discovery"]
    assert summary["status"] == "unavailable"
    assert "batch" in summary["reason"]
    scan.assert_not_called()


@pytest.mark.usefixtures("pyright_available")
def test_python_diff_start_reports_only_new_selected_diagnostics(git_repo, capsys):
    """Disabling discovery in pipeline_cli.run failed the pre-L1 receipt assertion."""
    baseline = os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1"
    repo = git_repo
    examples = {
        "undefined.py": ("def f() -> int:\n    return 1\n", "def f() -> int:\n    return missing\n"),
        "optional.py": ("def f(x: str | None) -> str:\n    return x or ''\n",
                        "def f(x: str | None) -> str:\n    return x.upper()\n"),
        "return_type.py": ("def f() -> int:\n    return 1\n", "def f() -> int:\n    return 'x'\n"),
    }
    debt = "def existing() -> int:\n    return 'existing'\n"
    _put(repo, "debt.py", debt)
    _put(repo, "outside.py", "x = 1\n")
    _commit(repo)
    _put(repo, "debt.py", "\n" + debt)
    _put(repo, "outside.py", "x = missing\n")
    for name, (clean, defective) in examples.items():
        _put(repo, name, defective)
        _put(repo, "clean_" + name, clean)
    argv = ["pipeline", "start", "--tier", "STANDARD", "--no-fix", "--root", str(repo)]
    if not baseline:
        for name in sorted(p.name for p in repo.glob("*.py") if p.name != "outside.py"):
            argv += ["--pyright-file", name]
    opened = _result(capsys, argv)
    assert opened["started"]["layers"] == {}
    if baseline:
        assert "pyright_discovery" not in opened
        return
    assert "pyright_discovery" in opened, "DIFF start omitted the pre-L1 receipt"
    summary = opened["pyright_discovery"]
    report = json.loads((repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert report["examined_tree"] == opened["started"]["base_tree"]
    assert {(d["file"], d["rule"]) for d in report["new_diagnostics"]} == {
        ("undefined.py", "reportUndefinedVariable"), ("optional.py", "reportOptionalMemberAccess"),
        ("return_type.py", "reportReturnType"),
    }


@pytest.mark.usefixtures("pyright_available")
def test_l5_type_regressions_are_advisory_and_use_prefix_tree(git_repo, capsys):
    """Disabling the pilot call in pipeline_state.record failed the L5 receipt assertion."""
    baseline = os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1"
    repo = git_repo
    debt = "def existing() -> int:\n    return 'existing'\n"
    valid = "\ndef changed() -> int:\n    return 1\n"
    _put(repo, "app.py", valid)
    _commit(repo)
    _put(repo, "app.py", debt + valid)
    _commit(repo)
    closed_audit(repo, no_pr=True, base="HEAD~1")
    run = start_fix(repo)
    _put(repo, "app.py", "\n" + debt + valid.replace("return 1", "return 'regressed'"))
    ps.record("L4", fixes=1, output=write_output(repo, [{"fix_id": "FIX-0", "finding": "F-1"}]),
              root=repo)
    args = ["pipeline", "record", "L5", "--root", str(repo), "--detail", "fixture tests green",
            "--test-cmd", "python -m pytest -q"]
    if not baseline:
        args.append("--pyright-advisory")
    l5 = _result(capsys, args)
    assert l5["recorded"] == "L5"
    if baseline:
        assert "pyright_advisory" not in l5
        return
    assert "pyright_advisory" in l5, "L5 omitted the advisory receipt"
    assert l5["pyright_advisory"]["new_diagnostics"] == 1, l5
    path = repo / l5["pyright_advisory"]["receipt"]
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["baseline_treeish"] == run.prefix_tree
    assert report["new_diagnostics"][0]["line"] == 6
    _put(repo, "app.py", "\n" + debt + valid.replace("return 1", "return 2"))
    clean = _result(capsys, args)
    assert clean["recorded"] == "L5"
    assert clean["outstanding"] == l5["outstanding"]
    assert clean["pyright_advisory"]["new_diagnostics"] == 0
    repaired = json.loads(path.read_text(encoding="utf-8"))
    assert repaired["examined_tree"] != report["examined_tree"]
