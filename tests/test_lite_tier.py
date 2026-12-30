"""The LITE tier: a single agent run (`/cca-lite`) held to the gate by the tools alone.

A LITE run has no fp-check and no architect. So the gate itself settles every CONFIRMED again
with the checker the run names, and owes the tool layers L5.4 and L5.6 in place of L6.
Each test below says which line it guards and how it was shown red.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest
from conftest import plan_output, write_output

from cca_checks import layer_checks, run_close, run_record, run_start
from cca_checks import pipeline_state as ps
from cca_checks.__main__ import main as cca_main
from cca_checks.toolpath import tool_unavailable_reason

_CLAIM = {"claim_type": "definedness", "file": "lite.py", "line": 2, "symbol": "missing_name"}


def _commit(repo, name, text):
    (repo / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", name], cwd=repo, check=True)


def _finding(priority="P1"):
    return {"id": "F-1", "auditor": "cca-lite", "category": "undefined-name",
            "defect_class": "logic-error", "priority": priority, "file": "lite.py", "line": 2,
            "claim": "missing_name is never defined", "high_stakes": False}


def _through_l2(repo, monkeypatch, priority="P1",
                source="def value():\n    return missing_name\n"):
    """A LITE run over lite.py through L2; by default its `value` returns a name nothing
    defines."""
    _commit(repo, "lite.py", source)
    monkeypatch.chdir(repo)
    state = run_start.start("LITE", root=repo)
    run_record.record("L1", detail="cca-lite", output=write_output(repo, [_finding(priority)]), root=repo)
    run_record.record("L2", counts={"unique": 1}, output=write_output(repo, [_finding(priority)]),
                      root=repo)
    return state


def _l25(repo, row, **counts):
    full = {"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0, **counts}
    return run_record.record("L2.5", counts=full, output=write_output(repo, [row]), root=repo)


def test_lite_owes_the_tool_layers_and_never_l6():
    """Invariant: LITE owes L5.4 and L5.6 when it fixes, and never L6 or the agent layers
    L2.6 and L5.5.
    Red 2026-12-13, tests/test_lite_tier.py::test_lite_owes_the_tool_layers_and_never_l6:
    in `cca_gate_core.required_layers`, `if not _lite(state):` became `if True:`; failed the
    first assertion, "Left contains one more item: 'L6'"."""
    core = ps.core
    state = {"tier": "LITE", "fix_audit": True}
    assert core.required_layers(state, True) == (
        "L1", "L2", "L2.5", "L3", "L4", "L5", "L5.4", "L5.6")
    assert core.required_layers(state, False) == ("L1", "L2", "L2.5", "L3")
    assert core.required_layers({**state, "no_fix": True}, True) == ("L1", "L2", "L2.5")


def test_lite_starts_only_in_diff_mode_and_dispatches_no_auditor(git_repo):
    """Invariant: a LITE run is a DIFF run with no L1 dispatch list.
    Red 2026-12-13, tests/test_lite_tier.py::test_lite_starts_only_in_diff_mode_and_dispatches_no_auditor:
    `if tier == "LITE" and mode != "DIFF":` in `pipeline_state.start` became `if False:`; the
    first `pytest.raises` failed, DID NOT RAISE. Second mutation: `if tier == "LITE":` in
    `dispatch_receipts.scope` became `if False:`; the second `pytest.raises` failed, the regex
    did not match "Codex --auditor list must include every core auditor for its tier"."""
    with pytest.raises(ps.RecordRefused, match="LITE run audits a diff only"):
        run_start.start("LITE", mode="HUNT", root=git_repo)
    with pytest.raises(ps.RecordRefused, match="dispatches no auditors"):
        run_start.start("LITE", client="codex", auditors=["bug-auditor"], root=git_repo)
    assert run_start.start("LITE", client="codex", root=git_repo).tier == "LITE"


def test_lite_l25_is_refused_unless_the_tool_gives_the_same_verdict(git_repo, monkeypatch):
    """Invariant: on LITE a CONFIRMED stands only if the checker the row names gives it again at
    record time, at the finding's own place. The first case was a false FALSE_POSITIVE until LITE
    stopped taking that verdict (tests/test_lite_dismissal.py); it is now a CONFIRMED that the
    named checker does not give.
    Red 2026-12-30, tests/test_lite_tier.py::test_lite_l25_is_refused_unless_the_tool_gives_the_same_verdict:
    `if again.verdict != "CONFIRMED":` in `_settle_again` became `if False:`; the first
    `pytest.raises` failed, DID NOT RAISE RecordRefused. The `_settle_again(value, row, root)` call
    in `_check_shape` replaced by `pass` reddens it too. With `layer_checks.py` of 505c970 the case
    without "settled_by" failed, "Regex pattern did not match": the refusal said UNCERTAIN alone."""
    reason = tool_unavailable_reason("pyright")
    if reason is not None:
        pytest.skip(reason)
    _through_l2(git_repo, monkeypatch)
    lied = {"id": "F-1", "verdict": "CONFIRMED",
            "settled_by": {**_CLAIM, "claim_type": "clock_leak"}}
    with pytest.raises(ps.RecordRefused, match="ast says FALSE_POSITIVE"):
        _l25(git_repo, lied, confirmed=1)
    bare = {"id": "F-1", "verdict": "CONFIRMED"}
    with pytest.raises(ps.RecordRefused,
                       match="no \"settled_by\".*P1 UNCERTAIN and a P2 or P3 DEFERRED"):
        _l25(git_repo, bare, confirmed=1)
    moved = {"id": "F-1", "verdict": "CONFIRMED", "settled_by": {**_CLAIM, "line": 1}}
    with pytest.raises(ps.RecordRefused, match="the finding's own place"):
        _l25(git_repo, moved, confirmed=1)
    honest = {"id": "F-1", "verdict": "CONFIRMED", "settled_by": _CLAIM}
    assert "L2.5" in _l25(git_repo, honest, confirmed=1).layers


def test_lite_refuses_a_verdict_only_fp_check_gives(git_repo, monkeypatch):
    """Invariant: DUPLICATE is fp-check's judgement, so a LITE L2.5 cannot give it.
    Red 2026-12-13, tests/test_lite_tier.py::test_lite_refuses_a_verdict_only_fp_check_gives:
    the `if verdict not in _LITE_VERDICTS:` refusal in `_settle_again` became `if False:`;
    `pytest.raises` failed, DID NOT RAISE."""
    _through_l2(git_repo, monkeypatch)
    with pytest.raises(ps.RecordRefused, match="which a LITE run cannot"):
        _l25(git_repo, {"id": "F-1", "verdict": "DUPLICATE"}, duplicate=1)


def test_a_lite_fix_records_l54_by_its_checks_and_closes_without_l6(git_repo, monkeypatch,
                                                                    capsys):
    """Invariant: a LITE run that fixed records L5.4 from the deterministic checks alone (no
    ledger, no auditor file), owes a RED proof for every planned fix (so `--no-proofs` is
    refused), and closes once the tool records L5.6, with no L6. The finding is settled by a
    repro test kept under `.claude/audits/`, which the tree fingerprint ignores.
    Red 2026-12-13, tests/test_lite_tier.py::test_a_lite_fix_records_l54_by_its_checks_and_closes_without_l6:
    in `fixaudit_record`, `if state.tier in pipeline_state.core.LIGHT_TIERS:` (the no auditor
    pass branch) became `if state.tier == "FAST":`; failed
    `assert cca_main(["fixaudit", "record", ...]) == 0` (2 == 0). Second mutation: in
    `cca_tautology_check.main`, the `--no-proofs` path's `if unproven:` became `if False:`;
    failed `assert cca_main(["tautology", "verify", "--no-proofs", "--record"]) == 2` (0 == 2).
    Third: the `--record` path's `if unproven:` became `if False:`; failed the FIX-9 assertion
    (0 == 2)."""
    test ="import lite\n\n\ndef test_value():\n    assert lite.value() == 1\n"
    repro = git_repo / ".claude" / "audits" / "repro" / "test_f1.py"
    repro.parent.mkdir(parents=True)
    repro.write_text(test, encoding="utf-8")
    settled = {"repro": ".claude/audits/repro/test_f1.py", "expect_error": "AssertionError"}
    _through_l2(git_repo, monkeypatch, priority="P2", source="def value():\n    return 0\n")
    _l25(git_repo, {"id": "F-1", "verdict": "CONFIRMED", "settled_by": settled}, confirmed=1)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(git_repo, to_fix=1), root=git_repo)
    assert cca_main(["tautology", "snapshot", "lite.py"]) == 0
    (git_repo / "lite.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    (git_repo / "test_lite.py").write_text(test, encoding="utf-8")
    fix = {"fix_id": "FIX-1", "finding": "F-1", "files": ["lite.py", "test_lite.py"],
           "sibling_patterns": [], "sibling_reason": "one module"}
    run_record.record("L4", fixes=1, output=write_output(git_repo, [fix]), root=git_repo)
    run_record.record("L5", detail="green", root=git_repo)
    assert cca_main(["fixaudit", "check", "--root", str(git_repo)]) == 0
    assert cca_main(["fixaudit", "record", "--root", str(git_repo)]) == 0
    capsys.readouterr()
    assert ps.load(git_repo).layers["L5.4"]["detail"].startswith("LITE checks:")
    with pytest.raises(ps.RecordRefused, match="L5.6 has no recorded verdict"):
        run_close.close(git_repo)
    assert cca_main(["tautology", "verify", "--no-proofs", "--record"]) == 2
    assert "every fix needs a RED proof" in capsys.readouterr().err
    assert cca_main(["tautology", "verify", "--proof", "FIX-9=test_lite.py::test_value",
                     "--record"]) == 2
    assert "no RED proof covers it" in capsys.readouterr().err
    assert cca_main(["tautology", "verify", "--proof", "FIX-1=test_lite.py::test_value",
                     "--record"]) == 0
    assert ps.load(git_repo).layers["L5.6"]["detail"].startswith("1 RED")
    assert run_close.close(git_repo) is not None


def test_the_red_proof_tool_reads_no_ledger_on_lite(git_repo, monkeypatch):
    """Invariant: a LITE run writes no disposition ledger, so the zero proof count is read from
    its stored L2 and L2.5, not refused for a missing ledger.
    Red 2026-12-13, tests/test_lite_tier.py::test_the_red_proof_tool_reads_no_ledger_on_lite:
    `if state.tier not in pipeline_state.core.LIGHT_TIERS and len(mine) < confirmed:` in
    `_planned_p1` became `if state.tier != "FAST" and ...`; failed with ValueError, the
    ledger holds 0 CONFIRMED row(s)."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    _through_l2(git_repo, monkeypatch, priority="P2")
    _l25(git_repo, {"id": "F-1", "verdict": "CONFIRMED"}, confirmed=1)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(git_repo, to_fix=1), root=git_repo)
    path = pathlib.Path(ps.__file__).parent / "plugin" / "tools" / "cca_tautology_check.py"
    spec = importlib.util.spec_from_file_location("cca_tautology_check_lite", path)
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, tool)
    spec.loader.exec_module(tool)
    assert tool._planned_p1() == 0
    stored = json.loads((git_repo / ".claude" / "audits" / "runs" / ps.load(git_repo).run_id
                         / "L2.json").read_text(encoding="utf-8"))
    assert stored[0]["priority"] == "P2"
