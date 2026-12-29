"""Integration tests for the tautological-test detector.

These build a real package with a real defect, snapshot it, fix it, and drive the
detector end-to-end — the check itself is about executing code, so testing it by
mocking would reproduce exactly the mistake it exists to catch.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cca_tautology_check as tc
import pytest

BUGGY = '''\
def net_payout(gross, fee_bps):
    """Payout net of a bps fee."""
    return gross + gross * (fee_bps / 100.0)
'''

FIXED = '''\
def net_payout(gross, fee_bps):
    """Payout net of a bps fee."""
    return gross - gross * (fee_bps / 10000.0)


def assert_sane(x):
    return x
'''

TESTS = '''\
from money import net_payout

def test_genuine_proof():
    # fails pre-fix (1500.0), passes post-fix (995.0)
    assert net_payout(1000.0, 50.0) == 995.0

def test_tautological():
    # passes both pre- and post-fix: proves nothing
    assert net_payout(1000.0, 0.0) == 1000.0

def test_errors_prefix():
    # imports a symbol only the FIX introduces -> ImportError pre-fix
    from money import assert_sane
    assert assert_sane(1) == 1
'''


@pytest.fixture
def proj(tmp_path, monkeypatch):
    (tmp_path / "money.py").write_text(BUGGY, encoding="utf-8")
    (tmp_path / "test_money.py").write_text(TESTS, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def snapshot_then_fix(proj):
    tc.cmd_snapshot([Path("money.py")], tc.DEFAULT_SNAPDIR)
    (proj / "money.py").write_text(FIXED, encoding="utf-8")   # Layer 4 applies the fix


def test_detects_genuine_proof_tautology_and_inconclusive(proj):
    snapshot_then_fix(proj)
    results = tc.verify([
        ("FIX-001", "test_money.py::test_genuine_proof"),
        ("FIX-002", "test_money.py::test_tautological"),
        ("FIX-003", "test_money.py::test_errors_prefix"),
    ])
    by = {r.finding: r.verdict for r in results}
    assert by["FIX-001"] == tc.RED             # really was red
    assert by["FIX-002"] == tc.TAUTOLOGICAL    # <- the detection
    assert by["FIX-003"] == tc.INCONCLUSIVE    # errored: not proof, not silently accepted


def test_working_tree_is_restored_to_the_FIXED_content(proj):
    snapshot_then_fix(proj)
    tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED


def test_restore_happens_even_when_a_proof_run_blows_up(proj, monkeypatch):
    snapshot_then_fix(proj)
    monkeypatch.setattr(tc, "_run_one", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED   # not left pre-fix


def test_fixed_content_is_stashed_before_any_revert(proj):
    snapshot_then_fix(proj)
    tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    stashed = tc.DEFAULT_SNAPDIR / "fixed" / "money.py"
    assert stashed.exists() and stashed.read_text(encoding="utf-8") == FIXED


def test_a_rerun_after_an_interrupted_verify_keeps_the_fix(proj, monkeypatch):
    """Invariant: the only copy of the fix survives a second verify after a killed one.

    Failure mode: a verify killed before its restore (a hung pre-fix test, a tool timeout)
    leaves the tree at pre-fix content and the fix only in fixed/. The next verify deleted
    fixed/, stashed the pre-fix tree as "fixed", reported RED and exited 0, so the fix was
    gone (STAKES-001, run 20261120T201246Z).
    Red: cca_checks/plugin/tools/test_cca_tautology_check.py::
    test_a_rerun_after_an_interrupted_verify_keeps_the_fix against the pre-fix tool; DID NOT
    RAISE SystemExit.
    """
    snapshot_then_fix(proj)
    fixed = tc.DEFAULT_SNAPDIR / "fixed" / "money.py"
    real_copy = shutil.copy2
    broken = {"on": True}

    def copy2(src, dst, *a, **k):
        # The restore (fixed/ back onto the tree) is cut off, as a kill would cut it off.
        if broken["on"] and Path(src).resolve() == fixed.resolve():
            raise PermissionError("restore interrupted")
        return real_copy(src, dst, *a, **k)

    monkeypatch.setattr(tc.shutil, "copy2", copy2)
    with pytest.raises(SystemExit, match="RESTORE FAILED"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    broken["on"] = False
    assert (proj / "money.py").read_text(encoding="utf-8") == BUGGY  # left reverted
    with pytest.raises(SystemExit, match="did not restore"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert fixed.read_text(encoding="utf-8") == FIXED


CAPTURED_HANDLED_ERROR_TESTS = '''\
import logging

import pytest
from money import net_payout

log = logging.getLogger("money")


@pytest.fixture
def fee():
    try:
        object().missing
    except AttributeError:
        log.exception("optional config absent, using defaults")
    return 50.0


def test_genuine_proof(fee):
    assert net_payout(1000.0, fee) == 995.0
'''


def test_a_handled_error_in_captured_log_does_not_hide_a_red_proof(proj):
    """Issue 145. Invariant: the verdict comes from the proof test's own outcome, so a test
    that reaches its failing assertion pre-fix is RED whatever its captured log shows.

    Failure mode: `_run_one` searched all of pytest's output for `AttributeError`, so a
    fixture's handled exception printed under "Captured log setup" turned a real red proof
    into INCONCLUSIVE (run 20261202T191931Z, FA-2-3).
    Red 2026-12-09: `cca_tautology_check.py` as on origin/master 4c19556; failed at
    `assert results[0].verdict == tc.RED` with INCONCLUSIVE ("AttributeError ... test never
    reached the code under test").
    """
    (proj / "test_money.py").write_text(CAPTURED_HANDLED_ERROR_TESTS, encoding="utf-8")
    snapshot_then_fix(proj)
    results = tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert results[0].verdict == tc.RED, results


def test_a_proof_that_hangs_pre_fix_times_out_and_restores_the_fix(proj, monkeypatch):
    """PERF-002 (self hunt run 20261120T201246Z). Invariant: a proof test that hangs
    against the pre-fix code ends as INCONCLUSIVE within the timeout, and the fixed content
    is put back. Failure mode: pytest ran with no timeout, so verify hung until something
    killed it and the tree stayed at the pre-fix code.
    Red: against the pre-fix tool the verify thread is still running after 20 s."""
    import threading

    from cca_checks import config

    (proj / "test_hang.py").write_text(
        "import time\nfrom money import net_payout\n\n"
        "def test_hangs():\n    time.sleep(40)\n", encoding="utf-8")
    snapshot_then_fix(proj)
    monkeypatch.setattr(config, "TIMEOUT_S", 3)
    out = []
    worker = threading.Thread(daemon=True, target=lambda: out.extend(
        tc.verify([("FIX-001", "test_hang.py::test_hangs")])))
    worker.start()
    worker.join(timeout=20)
    assert not worker.is_alive()
    assert [r.verdict for r in out] == [tc.INCONCLUSIVE]
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED


def test_a_proof_whose_child_hangs_with_capture_off_still_times_out(proj, monkeypatch):
    """BUG-002 of audit run 20261120T225224Z. Invariant: the timeout bounds verify even when
    the proof spawns a process that inherits pytest's output (capture off). Failure mode: on
    Windows, subprocess.run waited after the kill for every holder of its pipes, so the child
    kept verify blocked and the restore unrun. Red on Windows: still running after 60 s."""
    import threading

    from cca_checks import config

    (proj / "test_child.py").write_text(
        "import subprocess, sys, time\nfrom money import net_payout\n\n"
        "def test_child_hangs():\n"
        "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'])\n"
        "    time.sleep(120)\n", encoding="utf-8")
    snapshot_then_fix(proj)
    monkeypatch.setattr(config, "TIMEOUT_S", 25)  # pytest itself takes seconds to start
    out = []
    worker = threading.Thread(daemon=True, target=lambda: out.extend(
        tc.verify([("FIX-001", "test_child.py::test_child_hangs")], extra_pytest=["-s"])))
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive()
    assert [r.verdict for r in out] == [tc.INCONCLUSIVE]
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED


def test_a_second_verify_after_a_completed_one_still_runs(proj):
    """Control for the test above: a verify that restored the tree leaves fixed/ equal to
    it, so the next verify (a rework cycle) runs as before."""
    snapshot_then_fix(proj)
    tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    results = tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert [r.verdict for r in results] == [tc.RED]
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED


def test_a_verify_after_dropping_a_fix_still_runs(proj):
    """Control: a rework that reverts a file to its pre-fix content (a fix the regression
    gate asked to drop) is not mistaken for an interrupted verify."""
    snapshot_then_fix(proj)
    tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    (proj / "money.py").write_text(BUGGY, encoding="utf-8")
    tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert (proj / "money.py").read_text(encoding="utf-8") == BUGGY


def test_missing_snapshot_is_a_loud_error_not_a_silent_pass(proj):
    (proj / "money.py").write_text(FIXED, encoding="utf-8")   # fixed, but never snapshotted
    with pytest.raises(SystemExit, match="no snapshot"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])


def test_empty_snapshot_is_also_an_error(proj):
    tc.cmd_snapshot([Path("does_not_exist.py")], tc.DEFAULT_SNAPDIR)
    with pytest.raises(SystemExit, match="empty"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])


def test_cli_exit_code_is_nonzero_when_a_proof_is_not_a_proof(proj):
    snapshot_then_fix(proj)
    r = subprocess.run([sys.executable, str(Path(tc.__file__)), "verify",
                        "--proof", "FIX-002=test_money.py::test_tautological", "--json"],
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr          # it is a GATE, not a report
    assert json.loads(r.stdout)[0]["verdict"] == tc.TAUTOLOGICAL


def test_cli_exit_code_zero_when_all_proofs_genuine(proj):
    snapshot_then_fix(proj)
    r = subprocess.run([sys.executable, str(Path(tc.__file__)), "verify",
                        "--proof", "FIX-001=test_money.py::test_genuine_proof"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1/1 genuine" in r.stdout


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path, tmp_path_factory, monkeypatch):
    """A one commit repository that ignores .claude/ (local: tools/ has no conftest).

    It also gives the test its own open run registry, so `start` never writes to the
    real `~/.claude` (tests/conftest.py does the same for every other test).
    """
    registry = tmp_path_factory.mktemp("cca-registry") / "open-runs.json"
    monkeypatch.setenv("CCA_RUN_REGISTRY", str(registry))
    if shutil.which("git") is None:
        pytest.skip("git is required for tree fingerprints")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / ".gitignore").write_text(".claude/\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_l5_6_entry_fails_on_any_non_proof():
    """Node: test_l5_6_entry_fails_on_any_non_proof.

    Mutation: make _l5_6_entry always return status "done". Fails on the TAUTOLOGICAL case.

    Red 2026-10-10: _l5_6_entry always "done"; failed at
    `assert tc._l5_6_entry([red, taut])[0] == "failed"`
    """
    red = tc.ProofResult("FIX-1", "t::a", tc.RED, "")
    taut = tc.ProofResult("FIX-2", "t::b", tc.TAUTOLOGICAL, "")
    assert tc._l5_6_entry([red]) == ("done", "1 RED, 0 tautological, 0 inconclusive")
    assert tc._l5_6_entry([red, taut])[0] == "failed"


def test_no_proofs_record_needs_no_snapshot(git_repo, monkeypatch):
    """Node: test_no_proofs_record_needs_no_snapshot.

    Mutation: record with source="cli" instead of "tool" in _record. record refuses, so
    main returns non-zero and the `== 0` assertion fails.

    Red 2026-10-10: _record with source="cli"; failed at `assert tc.main() == 0` (2 == 0)
    """
    from cca_checks import pipeline_state as ps
    from cca_checks import run_brief, run_record, run_start
    # Layer outputs live under .claude/audits/, which the fingerprint ignores.
    out = git_repo / ".claude" / "audits" / "layer-output.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("[]", encoding="utf-8")
    # L3's file is an object of two id lists, not an array: record checks its shape.
    plan = git_repo / ".claude" / "audits" / "plan-output.json"
    plan.write_text('{"to_fix": [], "deferred": []}', encoding="utf-8")
    state = run_start.start("STANDARD", root=git_repo)
    # Step 1's receipt: `pipeline record L1` refuses a DIFF run without it.
    run = git_repo / ".claude" / "audits" / "runs" / state.run_id
    run.mkdir(parents=True, exist_ok=True)
    (run / run_brief.LOCAL_PRIOR).write_text('{"status": "unavailable", "block": ""}\n',
                                      encoding="utf-8")
    for layer, counts in (("L1", None), ("L2", {"unique": 0})):
        run_record.record(layer, counts=counts, output=out, root=git_repo)
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=out, root=git_repo)
    run_record.record("L2.6", source="tool", root=git_repo)
    run_record.record("L3", counts={"to_fix": 0}, output=plan, root=git_repo)
    (git_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    run_record.record("L4", fixes=1, output=out, root=git_repo)
    run_record.record("L5", root=git_repo)
    run_record.record("L5.4", source="tool", root=git_repo)
    monkeypatch.chdir(git_repo)
    monkeypatch.setattr(
        "sys.argv", ["cca_tautology_check.py", "verify", "--no-proofs", "--record"])
    assert tc.main() == 0
    state = ps.load(git_repo)
    assert state is not None
    assert state.layers["L5.6"]["detail"] == "0 proofs claimed (no P1 to prove)"


def test_verify_leaves_no_bytecode_behind_so_l5_does_not_go_stale(git_repo, monkeypatch):
    """The red-state proof must not change the tree fingerprint.

    Invariant: `fingerprint` taken after the fixed tests ran (what L5 records) equals the one
    taken after `verify` reverted to the pre-fix source, ran pytest there and restored the fix.
    The pre-fix run used to write `.pyc` files compiled from the pre-fix source, and the
    restore left them, so L5 went stale forever in a repository that does not ignore
    `__pycache__`. This workstation exports PYTHONDONTWRITEBYTECODE=1, which hides the bug, so
    the test removes it from the environment.

    Red 2026-10-10: baseline a8d7445 (`_run_one` passes no env); failed at
    `assert after == before`.
    """
    import importlib.util

    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    core_path = (Path(__file__).resolve().parents[1] / "hooks" / "cca_gate_core.py")
    spec = importlib.util.spec_from_file_location("cca_gate_core_for_test", core_path)
    assert spec is not None and spec.loader is not None
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)

    monkeypatch.chdir(git_repo)
    (git_repo / "money.py").write_text(BUGGY, encoding="utf-8")
    (git_repo / "test_money.py").write_text(TESTS, encoding="utf-8")
    snapshot_then_fix(git_repo)
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "test_money.py::test_genuine_proof", "-q",
         "-p", "no:cacheprovider"], capture_output=True, text=True,
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr          # L5: the fixed tests pass
    assert list(git_repo.rglob("money*.pyc")), "the scenario needs bytecode written by L5"
    before = core.fingerprint(git_repo)
    assert before

    results = tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert [r.verdict for r in results] == [tc.RED]
    after = core.fingerprint(git_repo)
    assert after == before


VENV_ONLY_TESTS = '''\
import venv_only_dep
from money import net_payout

def test_genuine_proof():
    assert net_payout(1000.0, venv_only_dep.FEE_BPS) == 995.0
'''


@pytest.fixture(scope="module")
def project_venv(tmp_path_factory):
    """A real venv holding `venv_only_dep`, a module the tool's own interpreter lacks.

    It reaches this interpreter's pytest through a .pth file, so it works whether or not
    the interpreter running the suite is itself a venv.
    """
    where = tmp_path_factory.mktemp("proj") / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(where)], check=True)
    exe = where / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    purelib = Path(subprocess.run(
        [str(exe), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        capture_output=True, text=True, check=True).stdout.strip())
    (purelib / "venv_only_dep.py").write_text("FEE_BPS = 50.0\n", encoding="utf-8")
    (purelib / "outer_site.pth").write_text(
        "\n".join(p for p in sys.path if p and Path(p).is_dir()) + "\n", encoding="utf-8")
    return exe


def _venv_proj(root, monkeypatch):
    (root / "money.py").write_text(BUGGY, encoding="utf-8")
    (root / "test_money.py").write_text(VENV_ONLY_TESTS, encoding="utf-8")
    monkeypatch.chdir(root)
    snapshot_then_fix(root)


def test_a_proof_runs_under_the_projects_own_venv(project_venv, monkeypatch):
    """Invariant: the red proof runs pytest with the project's `.venv` interpreter, so a test
    importing what only that venv installs is judged on its assertion.

    Failure mode: `_run_one` launched `sys.executable`, CCA's interpreter, so the import
    failed and a genuinely red proof came back INCONCLUSIVE (mutmut deferred run
    20261209T003907Z, FIX-001).
    Red 2026-12-09 on VPS2: mutation `python = sys.executable` for `python = target_python()`
    in `verify`; failed at `assert results[0].verdict == tc.RED` with INCONCLUSIVE ("1 error").
    """
    monkeypatch.delenv("CCA_TARGET_PYTHON", raising=False)
    _venv_proj(project_venv.parents[2], monkeypatch)
    results = tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert results[0].verdict == tc.RED, results


def test_a_proof_runs_under_the_configured_interpreter(project_venv, tmp_path, monkeypatch):
    """Invariant: CCA_TARGET_PYTHON names the interpreter for a project whose venv is not at
    `.venv` or `venv`. Failure mode as in the test above: INCONCLUSIVE on an ImportError.
    Red 2026-12-09 on VPS2: the same mutation; failed at `assert results[0].verdict == tc.RED`
    with INCONCLUSIVE ("1 error").
    """
    monkeypatch.setenv("CCA_TARGET_PYTHON", str(project_venv))
    _venv_proj(tmp_path, monkeypatch)
    results = tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert results[0].verdict == tc.RED, results


def test_a_configured_interpreter_that_is_missing_stops_before_any_revert(proj, monkeypatch):
    """A CCA_TARGET_PYTHON naming no file is refused, and the tree keeps the fix.

    Red 2026-12-09 on VPS2: the same mutation; failed with DID NOT RAISE SystemExit.
    """
    monkeypatch.setenv("CCA_TARGET_PYTHON", str(proj / "no" / "python"))
    snapshot_then_fix(proj)
    with pytest.raises(SystemExit, match="CCA_TARGET_PYTHON"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED
    assert not (tc.DEFAULT_SNAPDIR / tc.IN_PROGRESS).exists()


def test_verify_refuses_without_the_package_that_chooses_the_interpreter(proj, monkeypatch):
    """Invariant: verify takes its interpreter from cca_checks.interpreter or does not run.

    Failure mode: a copy run without the package would fall back to its own interpreter,
    which is the defect `target_python` removes.
    Red 2026-12-09 on VPS2: `cca_tautology_check.py` as on origin/master 7bab30d; failed
    with DID NOT RAISE SystemExit.
    """
    monkeypatch.setitem(sys.modules, "cca_checks.interpreter", None)
    snapshot_then_fix(proj)
    with pytest.raises(SystemExit, match="cca_checks package"):
        tc.verify([("FIX-001", "test_money.py::test_genuine_proof")])
    assert (proj / "money.py").read_text(encoding="utf-8") == FIXED


@pytest.mark.parametrize(("module", "ask"), [
    ("owed_proofs", lambda: tc.main(["verify", "--no-proofs", "--record"])),
    ("proof_evidence", lambda: tc._access_problem(
        tc.ProofResult("FIX-001", "test_money.py::test_genuine_proof", tc.RED, ""),
        {"route": "/r", "intruder": "a", "owner": "b", "control": "test_money.py::test_c"})),
])
def test_a_package_older_than_the_tool_is_refused_and_records_nothing(
        proj, monkeypatch, module, ask):
    """Invariant: a package without the modules this tool needs stops the tool, by name.

    Failure mode: an upgrade that replaced `.claude/tools/` alone leaves a new tool beside an
    older package. Read as "not installed", the missing module would say the run owes no proof
    and L5.6 would be recorded with none.
    Red 2026-12-29 on a Linux host: `_owed_proofs` returning None for every ImportError failed the
    first case with "L5.6 was recorded"; `_evidence` re-raising the import error failed the second,
    where ModuleNotFoundError came out in place of SystemExit.
    """
    monkeypatch.delattr(f"cca_checks.{module}", raising=False)
    monkeypatch.setitem(sys.modules, f"cca_checks.{module}", None)
    monkeypatch.setattr(tc, "_record", lambda *_a, **_k: pytest.fail("L5.6 was recorded"))
    with pytest.raises(SystemExit, match="older version; install the version this tool came"):
        ask()
