"""Exercise the pilot entry points using temporary Git trees."""

import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import write_output
from test_fix_runs import closed_audit, git, start_fix

from cca_checks import pipeline_state as ps
from cca_checks import run_record, toolpath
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


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.usefixtures("pyright_available")
def test_discovery_uses_checkout_identity_for_selected_file_case(git_repo, capsys):
    """At a8bea23 the files assertion failed because discovery skipped the Windows case alias."""
    repo = git_repo
    for name in ("sample.py", "second.py", "outside.py"):
        _put(repo, name, "value = 1\n")
    _commit(repo)
    for name in ("sample.py", "second.py", "outside.py"):
        _put(repo, name, "value = 2\n")
    alias = repo / "SAMPLE.py"
    expected = ["sample.py", "second.py"] if alias.is_file() else ["second.py"]

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(repo), "--pyright-file", "SAMPLE.py",
                              "--pyright-file", "Sample.py", "--pyright-file", "second.py"])

    summary = opened["pyright_discovery"]
    report = json.loads((repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert report["files"] == expected


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.parametrize("same_file", [True, False], ids=["same-file", "distinct-files"])
def test_discovery_uses_checkout_identity_for_normalized_names(
    git_repo, capsys, monkeypatch, same_file,
):
    """At fix audit pass 1 the files assertion failed because discovery skipped the Unicode alias."""
    from cca_checks import pyright_pilot

    git_name, selection = "caf\u00e9.py", "CAFE\u0301.py"
    for name in (git_name, "second.py"):
        _put(git_repo, name, "value = 1\n")
    _commit(git_repo)
    for name in (git_name, "second.py"):
        _put(git_repo, name, "value = 2\n")

    def checkout_samefile(path, other):
        assert (path.name, other.name) == (selection, git_name)
        return same_file

    monkeypatch.setattr(type(git_repo), "samefile", checkout_samefile)
    monkeypatch.setattr(pyright_pilot, "resolve_tool", lambda *_: "pyright-fixture")
    monkeypatch.setattr(pyright_pilot, "_scan", lambda exe, root, paths, skipped: {
        "files": paths, "version": "fixture", "diagnostics": [], "gaps": {},
    })

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", selection,
                              "--pyright-file", "second.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert report["files"] == ([git_name, "second.py"] if same_file else ["second.py"])


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.parametrize("rejected", ["package", "module.py", None], ids=["directory", "file", "allowed"])
def test_discovery_validates_windows_snapshot_components(git_repo, capsys, monkeypatch, rejected):
    """At 37a99558 a disallowed directory or file component incorrectly reported complete."""
    import ntpath

    from cca_checks import pyright_pilot

    (git_repo / "app.py").unlink()
    _commit(git_repo)
    (git_repo / "package").mkdir()
    _put(git_repo, "package/module.py", "value = 1\n")
    real_run = pyright_pilot.subprocess.run
    blob_reads = []

    def observe_git(command, *args, **kwargs):
        if isinstance(command, list) and command[-2:] == ["cat-file", "--batch"]:
            blob_reads.append(command)
        return real_run(command, *args, **kwargs)

    def scan_snapshot(exe, root, paths, skipped):
        files = [name for name in paths if (root / name).is_file()]
        return {"files": files, "version": "fixture", "diagnostics": [], "gaps": {}}

    scan = Mock(side_effect=scan_snapshot)
    monkeypatch.setattr(pyright_pilot, "sys",
                        SimpleNamespace(platform="win32", version=pyright_pilot.sys.version))
    monkeypatch.setattr(ntpath, "isreserved", lambda component: component == rejected, raising=False)
    monkeypatch.setattr(pyright_pilot.subprocess, "run", observe_git)
    monkeypatch.setattr(pyright_pilot, "resolve_tool", lambda *_: "pyright-fixture")
    monkeypatch.setattr(pyright_pilot, "_scan", scan)

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "package/module.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    if rejected is not None:
        assert summary["status"] == "unavailable", report
        assert report["reason"] == "a Python path contains a reserved Windows component"
        assert blob_reads == []
        scan.assert_not_called()
    else:
        assert summary["status"] == "complete", report
        assert report["files"] == ["package/module.py"]
        assert len(blob_reads) == 1


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
def test_legacy_windows_snapshot_component_policy(monkeypatch):
    """An allow-all legacy fallback failed the reserved-name classification assertion."""
    import ntpath

    from cca_checks import pyright_pilot

    monkeypatch.delattr(ntpath, "isreserved", raising=False)
    reserved = (
        "cOn.py", "AUX .module.py", "NUL", "PRN", "CONIN$", "conout$.py",
        "COM9", "lpt1.py", "COM\u00b9.py", "LPT\u00b2", "LPT\u00b3.py",
        "package.", "package ", "bad?name.py", "bad\x1fname.py",
    )
    allowed = ("package", "module.py", ".private", "com0.py", "lpt10.py", "console.py")
    assert all(pyright_pilot._windows_reserved_component(name) for name in reserved)
    assert not any(pyright_pilot._windows_reserved_component(name) for name in allowed)


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.parametrize("collision", [True, False], ids=["collision", "distinct-paths"])
def test_discovery_reports_snapshot_path_collision(git_repo, capsys, monkeypatch, collision):
    """At 33cd3572 discovery reported complete and failed the unavailable assertion."""
    from cca_checks import pyright_pilot

    _put(git_repo, "first.py", "value = 1\n")
    _put(git_repo, "second.py", "value = 2\n")
    real_open = type(git_repo).open

    def snapshot_open(path, mode="r", *args, **kwargs):
        if (collision and mode in {"wb", "xb"} and path.name == "second.py"
                and path.parent.name == "after"
                and path.parent.parent.name.startswith("cca-pyright-")):
            path = path.with_name("first.py")
        return real_open(path, mode, *args, **kwargs)

    examined_sources = []

    def scan_snapshot(exe, root, paths, skipped):
        files = [name for name in paths if (root / name).is_file()]
        if root.name == "after":
            examined_sources.extend((root / name).read_text(encoding="utf-8") for name in files)
        return {"files": files, "version": "fixture", "diagnostics": [], "gaps": {}}

    scan = Mock(side_effect=scan_snapshot)
    monkeypatch.setattr(type(git_repo), "open", snapshot_open)
    monkeypatch.setattr(pyright_pilot, "resolve_tool", lambda *_: "pyright-fixture")
    monkeypatch.setattr(pyright_pilot, "_scan", scan)

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "first.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    if collision:
        assert summary["status"] == "unavailable", report
        assert report["reason"] == "Python snapshot paths collide on this filesystem"
        scan.assert_not_called()
    else:
        assert summary["status"] == "complete", report
        assert report["files"] == ["first.py"]
        assert examined_sources == ["value = 1\n"]


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.usefixtures("pyright_available")
@pytest.mark.parametrize("renamed", [False, True], ids=["same-path", "rename"])
def test_diagnostics_follow_their_source_sites(git_repo, capsys, renamed):
    """At 3587aa1 the same-path receipt had no new diagnostics and failed the line 12 assertion."""
    repo = git_repo
    original = (
        "def repaired() -> int:\n    return 'x'\n\n\n"
        "def existing() -> int:\n    return 'x'\n\n\n"
        "def regressed() -> int:\n    return 1\n"
    )
    _put(repo, "app.py", original)
    _commit(repo)
    name = "renamed.py" if renamed else "app.py"
    if renamed:
        git(repo, "mv", "app.py", name)
    _put(repo, name, "# Shift the existing diagnostic.\n\n" + original.replace(
        "return 'x'", "return 1", 1,
    ).replace("regressed() -> int:\n    return 1", "regressed() -> int:\n    return 'x'"))

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(repo), "--pyright-file", name])
    summary = opened["pyright_discovery"]
    report = json.loads((repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert [(d["file"], d["line"], d["rule"]) for d in report["new_diagnostics"]] == [
        (name, 12, "reportReturnType"),
    ]


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.usefixtures("pyright_available")
def test_diagnostics_follow_source_sites_with_bare_cr(git_repo, capsys):
    """The pass 1 raw blob diff reported line 3 as new and failed the empty list assertion."""
    source = b"def existing() -> int:\r    return 'x'\r"
    path = git_repo / "app.py"
    path.write_bytes(source)
    _commit(git_repo)
    path.write_bytes(b"# Shift the existing diagnostic.\r" + source)

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "app.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert [d["line"] for d in report["baseline"]["diagnostics"]] == [2]
    assert [d["line"] for d in report["examined"]["diagnostics"]] == [3]
    assert report["new_diagnostics"] == []


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.usefixtures("pyright_available")
def test_diagnostic_line_comparison_reports_scratch_failure(git_repo, capsys, monkeypatch):
    """The pass 1 raw blob diff returned complete and failed the unavailable assertion."""
    source = "def existing() -> int:\n    return 'x'\n"
    _put(git_repo, "app.py", source)
    _commit(git_repo)
    _put(git_repo, "app.py", "# Shift the existing diagnostic.\n" + source)
    write = type(git_repo).write_bytes

    def write_bytes(path, content):
        if path.name == "diff-before":
            raise OSError("fixture: comparison scratch write failed")
        return write(path, content)

    monkeypatch.setattr(type(git_repo), "write_bytes", write_bytes)

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "app.py"])
    summary = opened["pyright_discovery"]
    assert summary["status"] == "unavailable"
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert report["reason"] == "fixture: comparison scratch write failed"


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
@pytest.mark.usefixtures("pyright_available")
def test_unicode_separator_in_string_preserves_diagnostic_anchor(git_repo, capsys):
    """At b1fd1d5 the empty new diagnostics assertion failed with a false new error at line 3."""
    source = "label = 'a'\ndef existing() -> int:\n    return 'x'\n"
    _put(git_repo, "app.py", source)
    _commit(git_repo)
    _put(git_repo, "app.py", source.replace("'a'", "'a\u2028b'", 1))

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "app.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    assert [d["line"] for d in report["baseline"]["diagnostics"]] == [3]
    assert [d["line"] for d in report["examined"]["diagnostics"]] == [3]
    assert report["new_diagnostics"] == []


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
def test_discovery_bounds_overlapping_diagnostic_anchors(git_repo, capsys, monkeypatch):
    """At 64823d43 with CODE-001 applied, full spans failed the anchor preview assertion."""
    from cca_checks import pyright_pilot

    prefix = "value = '" + "x" * 512
    _put(git_repo, "app.py", f"{prefix}a'\n")
    _commit(git_repo)
    _put(git_repo, "app.py", f"{prefix}b'\n")
    run = subprocess.run

    def run_pyright(command, *args, **kwargs):
        if command[0] != "pyright-fixture":
            return run(command, *args, **kwargs)
        diagnostics = [
            {"file": str(kwargs["cwd"] / "app.py"), "severity": "error",
             "rule": "reportAssignmentType", "message": message,
             "range": {"start": {"line": 0, "character": 0},
                       "end": {"line": 0, "character": 5}}}
            for message in ("First diagnostic", "Second diagnostic")
        ]
        stdout = json.dumps({
            "version": "fixture", "generalDiagnostics": diagnostics,
            "summary": {"filesAnalyzed": 1, "errorCount": 2, "warningCount": 0,
                        "informationCount": 0},
        })
        return subprocess.CompletedProcess(command, 1, stdout, "")

    monkeypatch.setattr(subprocess, "run", run_pyright)
    monkeypatch.setattr(pyright_pilot, "resolve_tool", lambda *_: "pyright-fixture")

    opened = _result(capsys, ["pipeline", "start", "--tier", "STANDARD", "--no-fix",
                              "--root", str(git_repo), "--pyright-file", "app.py"])
    summary = opened["pyright_discovery"]
    report = json.loads((git_repo / summary["receipt"]).read_text(encoding="utf-8"))
    assert summary["status"] == "complete", report
    baseline = report["baseline"]["diagnostics"]
    examined = report["examined"]["diagnostics"]
    assert len(baseline) == len(examined) == len(report["new_diagnostics"]) == 2
    assert all(
        diag["anchor"] == prefix[:200] for diag in baseline + examined + report["new_diagnostics"]
    )
    assert pyright_pilot._key(baseline[0], "app.py") != pyright_pilot._key(examined[0], "app.py")


@pytest.mark.skipif(
    os.environ.get("CCA_PYRIGHT_BASELINE_COMPARISON") == "1",
    reason="the baseline predates the Pyright pilot",
)
def test_interrupted_l5_keeps_previous_pyright_receipt(git_repo, monkeypatch):
    """At 0c271210 the previous receipt bytes changed despite the failed L5 state write."""
    from cca_checks import pyright_pilot

    repo = git_repo
    _put(repo, "app.py", "value = 1\n")
    _commit(repo)
    _put(repo, "app.py", "value = 2\n")
    _commit(repo)
    closed_audit(repo, no_pr=True, base="HEAD~1")
    start_fix(repo)
    _put(repo, "app.py", "value = 3\n")
    run_record.record("L4", fixes=1, output=write_output(repo, [{"fix_id": "FIX-0", "finding": "F-1"}]),
                      root=repo)
    monkeypatch.setattr(pyright_pilot, "_compare", lambda *_: {"status": "complete"})

    def record_l5():
        state = run_record.record("L5", root=repo, test_cmds=["python -m pytest -q"], pyright_advisory=True)
        return state.layers["L5"]

    first = record_l5()
    first_path = repo / first["pyright_advisory"]["receipt"]
    first_bytes = first_path.read_bytes()
    assert json.loads(first_bytes)["examined_tree"] == first["tree"]

    def fail_write(state, root):
        raise OSError("fixture: L5 state write failed")

    _put(repo, "app.py", "value = 4\n")
    with monkeypatch.context() as interrupted:
        interrupted.setattr(ps, "_write", fail_write)
        with pytest.raises(OSError, match="fixture: L5 state write failed"):
            record_l5()

    assert ps.load(repo).layers["L5"] == first
    assert first_path.read_bytes() == first_bytes
    retry = record_l5()
    retry_path = repo / retry["pyright_advisory"]["receipt"]
    assert ps.load(repo).layers["L5"] == retry
    assert retry["tree"] != first["tree"]
    assert retry_path != first_path
    assert json.loads(retry_path.read_bytes())["examined_tree"] == retry["tree"]
    assert first_path.read_bytes() == first_bytes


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
    run_record.record("L4", fixes=1, output=write_output(repo, [{"fix_id": "FIX-0", "finding": "F-1"}]),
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
    repaired_path = repo / clean["pyright_advisory"]["receipt"]
    repaired = json.loads(repaired_path.read_text(encoding="utf-8"))
    assert repaired["examined_tree"] != report["examined_tree"]
