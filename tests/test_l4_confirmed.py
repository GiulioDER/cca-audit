"""`record L4` accepts a fix for a finding L2.5 confirmed, and refuses one for any other id."""

from __future__ import annotations

import pathlib

import pytest
from conftest import (
    append_ledger,
    batch_run,
    findings_output,
    plan_output,
    verdicts_output,
    write_output,
)
from test_fix_runs import closed_audit, edit, entry, git, plan, record_l4, start_fix, through_l26
from test_lite_tier import _l25, _through_l2

from cca_checks import fix_runs, layer_checks, queue_steps, run_close, run_record, run_start
from cca_checks import pipeline_state as ps


def lite_run(repo, monkeypatch, *, run_id="lite", **others):
    """A LITE run through L3 with its fix in the tree: F-1 is CONFIRMED and planned, and
    `others` counts the verdicts of the findings after it."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    total = 1 + sum(others.values())
    run_start.start("LITE", run_id=run_id, root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": total}, output=findings_output(repo, total), root=repo)
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0,
                                      **others},
                      output=verdicts_output(repo, confirmed=1, **others), root=repo)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(repo, to_fix=1), root=repo)
    edit(repo)


def deferred_run(repo):
    """The deferred run `second` of a closed no-fix run with two P3 findings (`judge_deferred`)."""
    through_l26(repo, ["P3", "P3"], run_id="parent", no_fix=True)
    run_close.close(root=repo)
    judge_deferred(repo, "second")


def judge_deferred(repo, run_id):
    """A deferred run of `parent` through L3 with its fix in the tree: F-1 is CONFIRMED and
    planned, F-2 is UNCERTAIN."""
    run_start.start("STANDARD", "DEFERRED", parent="parent", run_id=run_id, root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": 2},
                      output=findings_output(repo, 2, priorities={"F-1": "P3", "F-2": "P3"}),
                      root=repo)
    append_ledger(repo, run_id, 1)
    append_ledger(repo, run_id, 1, verdict="UNCERTAIN")
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 1, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=1, uncertain=1), root=repo)
    run_record.record("L2.6", detail="0 cells", source="tool", root=repo)
    plan(repo, to_fix=["F-1"])
    edit(repo)


def layers(repo) -> dict:
    state = ps.load(repo)
    assert state is not None
    return state.layers


def stored_file(repo, run_id="lite") -> pathlib.Path:
    return pathlib.Path(repo) / ".claude" / "audits" / "runs" / run_id / "L2.5.json"


def refused_then_corrected(repo, wrong, why):
    """L4 is refused with `wrong` in it and not recorded; without that entry it is recorded."""
    with pytest.raises(ps.RecordRefused, match=why):
        record_l4(repo, "F-1", wrong)
    assert "L4" not in layers(repo)
    assert "L4" in record_l4(repo, "F-1").layers


@pytest.mark.parametrize("others, wrong, why", [
    ({"uncertain": 1}, "F-2", r"answers F-2 \(UNCERTAIN\),"),
    ({"fp": 1}, "F-2", r"answers F-2 \(FALSE_POSITIVE\),"),
    ({"unverified": 1}, "F-2", r"answers F-2 \(DEFERRED\),"),
    ({}, "F-9", r"answers F-9 \(L2\.5 judged no such finding\),"),
], ids=["uncertain", "false-positive", "deferred", "unknown"])
def test_a_lite_run_fixes_only_what_l25_confirmed(git_repo, monkeypatch, others, wrong, why):
    """Invariant: a LITE run, which has no architect, records no fix for a finding that is
    unconfirmed or does not exist, and taking the entry out is enough to go on.

    Red 2026-12-30: with `cca_checks/layer_checks.py` of commit 3204adc, all four cases failed at
    `pytest.raises` in `refused_then_corrected`, "DID NOT RAISE RecordRefused".
    """
    lite_run(git_repo, monkeypatch, **others)
    refused_then_corrected(git_repo, wrong, why)


@pytest.mark.parametrize("wrong, why", [
    ("F-2", r"answers F-2 \(UNCERTAIN\),"),
    ("F-9", r"answers F-9 \(L2\.5 judged no such finding\),"),
], ids=["uncertain", "unknown"])
def test_a_deferred_run_fixes_only_what_l25_confirmed(git_repo, wrong, why):
    """Invariant: the same holds for the P3 fixes of a deferred run, whose L2.5 may not give
    DEFERRED.

    Red 2026-12-30: with `cca_checks/layer_checks.py` of commit 3204adc, both cases failed at
    `pytest.raises` in `refused_then_corrected`, "DID NOT RAISE RecordRefused".
    """
    deferred_run(git_repo)
    refused_then_corrected(git_repo, wrong, why)


def test_a_batch_run_of_an_older_version_fixes_only_what_l25_confirmed(git_repo):
    """Invariant: the same holds for a run that fixes everything it plans in one batch.

    Red 2026-12-30: with `cca_checks/layer_checks.py` of commit 3204adc, it failed at
    `pytest.raises` in `refused_then_corrected`, "DID NOT RAISE RecordRefused".
    """
    through_l26(git_repo, ["P2", "P2"], uncertain=1)
    batch_run(git_repo)
    plan(git_repo, to_fix=["F-1"])
    edit(git_repo)
    refused_then_corrected(git_repo, "F-2", r"answers F-2 \(UNCERTAIN\),")


def test_a_fix_run_whose_finding_lost_its_confirmation_records_no_fix(git_repo):
    """Invariant: a fix run that judged its finding again, after the plan was carried over, and
    left it UNCERTAIN records no fix for it.

    Red 2026-12-30: with `cca_checks/layer_checks.py` of commit 3204adc, it failed at
    `pytest.raises`, "DID NOT RAISE RecordRefused". With the refusal giving a fix run the text of
    the other modes, "correct or remove those entries, ...", it failed at
    `assert "undo this run's edits" in ...`.
    """
    closed_audit(git_repo)
    state = start_fix(git_repo)
    append_ledger(git_repo, state.run_id, 1, verdict="UNCERTAIN")
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 1, "duplicate": 0},
                      output=verdicts_output(git_repo, uncertain=1), root=git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match=r"answers F-1 \(UNCERTAIN\),") as refused:
        record_l4(git_repo, "F-1")
    assert "L4" not in layers(git_repo)
    assert "undo this run's edits" in str(refused.value)
    assert "pipeline end-fix --as blocked" in str(refused.value)
    git(git_repo, "checkout", "--", "app.py")
    fix_runs.end("blocked", "no longer confirmed", root=git_repo)
    assert run_close.close(root=git_repo) is not None
    assert entry(git_repo)["status"] == "blocked"


def test_a_fix_run_whose_finding_went_stale_is_told_to_drop_it(git_repo):
    """Invariant: for a finding L2.5 found STALE, one of the verdicts `end-fix --as dropped` takes,
    the refusal names that ending, and following it closes the run.

    Red 2026-12-30: with the refusal giving a fix run the text of the other modes, "correct or
    remove those entries, ...", it failed at `pytest.raises`, "Regex pattern did not match".
    """
    closed_audit(git_repo)
    state = start_fix(git_repo)
    append_ledger(git_repo, state.run_id, 1, verdict="STALE")
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0,
                                      "stale": 1},
                      output=verdicts_output(git_repo, stale=1), root=git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="pipeline end-fix --as dropped"):
        record_l4(git_repo, "F-1")
    git(git_repo, "checkout", "--", "app.py")
    fix_runs.end("dropped", "the code moved on", root=git_repo)
    assert run_close.close(root=git_repo) is not None
    assert entry(git_repo)["status"] == "dropped"


def refused_for_lost_verdicts(repo) -> str:
    """The refusal of L4 over lost verdicts, which names one way out and no repair of L2.5."""
    with pytest.raises(ps.RecordRefused) as refused:
        record_l4(repo, "F-1")
    told = str(refused.value)
    assert "L4 cannot be recorded without the verdicts of L2.5" in told
    assert "record L2.5 again" not in told
    assert "Undo this run's edits and only those" in told
    assert "pipeline abort --reason" in told and "/audit-fix continue" in told
    return told


def undo_and_abort(repo, file="app.py"):
    git(repo, "checkout", "--", file)
    run_close.abort("the stored L2.5 was lost", root=repo)


@pytest.mark.parametrize("damage", [None, b"{"], ids=["lost", "unreadable"])
def test_lost_verdicts_refuse_the_first_l4_of_a_deferred_run(git_repo, damage):
    """Invariant: a verdict file that is gone or unreadable is not read as holding nothing, and
    following the refusal to a new deferred run of the same parent ends in an accepted L4.

    Red 2026-12-30: with `cca_checks/layer_checks.py` and `cca_checks/false_positives.py` of commit
    3204adc, both cases failed at `pytest.raises`, "DID NOT RAISE RecordRefused". With the refusal that
    still offered to record L2.5 again, both failed at `assert "record L2.5 again" not in told`.
    """
    deferred_run(git_repo)
    stored = stored_file(git_repo, "second")
    if damage is None:
        stored.unlink()
    else:
        stored.write_bytes(damage)
    refused_for_lost_verdicts(git_repo)
    assert "L4" not in layers(git_repo)
    undo_and_abort(git_repo)
    judge_deferred(git_repo, "third")
    assert "L4" in record_l4(git_repo, "F-1").layers


def test_lost_verdicts_do_not_send_a_fix_run_to_judge_its_fixed_code(git_repo):
    """Invariant: at the first L4 of a fix run the bug is already fixed in the tree, so L2.5
    recorded again can call it STALE and the finding can be dropped. The refusal does not
    offer that, and following it keeps the finding in the queue and ends in an accepted L4.

    Red 2026-12-30: with `cca_checks/layer_checks.py` and `cca_checks/false_positives.py` of commit
    3204adc, it failed at `pytest.raises`, "DID NOT RAISE RecordRefused". With the refusal that
    still offered to record L2.5 again, it failed at `assert "record L2.5 again" not in told`.
    """
    closed_audit(git_repo)
    state = start_fix(git_repo)
    edit(git_repo)
    stored_file(git_repo, state.run_id).unlink()
    refused_for_lost_verdicts(git_repo)
    undo_and_abort(git_repo)
    queue_steps.refresh(git_repo)
    assert entry(git_repo)["status"] == "pending"
    run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=git_repo)
    edit(git_repo)
    assert "L4" in record_l4(git_repo, "F-1").layers


def test_a_lite_run_that_cannot_repair_is_told_to_start_without_its_edits(git_repo, monkeypatch):
    """Invariant: at the first L4 of a LITE run the fix is in the tree, so its repro no longer
    confirms the bug and L2.5 cannot be recorded as CONFIRMED again. The refusal has this run's
    edits undone before a new run starts: one started over them has the fix in its base, so it
    would owe no L4, L5, L5.4 or red proof for it.

    Red 2026-12-30: with `cca_checks/layer_checks.py` and `cca_checks/false_positives.py` of commit
    3204adc, it failed at `pytest.raises`, "DID NOT RAISE RecordRefused". With the refusal that
    still offered to record L2.5 again, it failed at `assert "record L2.5 again" not in told`.
    """
    test = "import lite\n\n\ndef test_value():\n    assert lite.value() == 1\n"
    repro = git_repo / ".claude" / "audits" / "repro" / "test_f1.py"
    repro.parent.mkdir(parents=True)
    repro.write_text(test, encoding="utf-8")
    row = {"id": "F-1", "verdict": "CONFIRMED", "settled_by": {
        "repro": ".claude/audits/repro/test_f1.py", "expect_error": "AssertionError"}}
    state = _through_l2(git_repo, monkeypatch, source="def value():\n    return 0\n")
    _l25(git_repo, row, confirmed=1)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(git_repo, to_fix=1),
                      root=git_repo)
    (git_repo / "lite.py").write_text("def value():\n    return 1  # fixed\n", encoding="utf-8")
    stored_file(git_repo, state.run_id).unlink()
    refused_for_lost_verdicts(git_repo)
    with pytest.raises(ps.RecordRefused, match="L2.5 gives F-1 CONFIRMED, but"):
        _l25(git_repo, row, confirmed=1)
    undo_and_abort(git_repo, "lite.py")
    again = run_start.start("LITE", run_id="again", root=git_repo)
    assert "# fixed" not in git(git_repo, "show", f"{again.base_tree}:lite.py")


def test_lost_verdicts_refuse_a_repeated_l4_and_a_new_run_is_the_way_out(git_repo, monkeypatch):
    """Invariant: when a repair records L4 again over a lost file, the refusal keeps the recorded
    L4 and names an abort, and following it ends in an accepted L4.

    Red 2026-12-30: with `cca_checks/layer_checks.py` and `cca_checks/false_positives.py` of commit
    3204adc, it failed at `pytest.raises`, "DID NOT RAISE RecordRefused". With the refusal that
    began its way out "This run has recorded L4", it failed at
    `assert "Undo this run's edits and only those" in told`.
    """
    lite_run(git_repo, monkeypatch)
    before = record_l4(git_repo, "F-1").layers["L4"]
    edit(git_repo, "# the repair\n")
    stored_file(git_repo).unlink()
    assert "This run has recorded L4" not in refused_for_lost_verdicts(git_repo)
    assert layers(git_repo)["L4"] == before
    undo_and_abort(git_repo)
    lite_run(git_repo, monkeypatch, run_id="again")
    assert "L4" in record_l4(git_repo, "F-1").layers


def test_an_altered_verdict_is_refused(git_repo, monkeypatch):
    """Invariant: a stored verdict changed by hand to CONFIRMED does not let the fix in, because
    the file no longer agrees with the counts L2.5 was recorded with.

    Red 2026-12-30: with `cca_checks/layer_checks.py` of commit 3204adc, it failed at
    `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    lite_run(git_repo, monkeypatch, uncertain=1)
    stored = stored_file(git_repo)
    stored.write_text(stored.read_text(encoding="utf-8").replace("UNCERTAIN", "CONFIRMED"),
                      encoding="utf-8")
    with pytest.raises(ps.RecordRefused, match="disagrees with its counts"):
        record_l4(git_repo, "F-1", "F-2")


def test_an_l4_without_fixes_needs_no_verdict(git_repo):
    """Control, green before and after: over an empty plan `[]` is recorded whatever L2.5 says,
    its file lost included."""
    through_l26(git_repo, ["P2"], run_id="lite")
    plan(git_repo, queue=["F-1"])
    stored_file(git_repo).unlink()
    state = run_record.record("L4", fixes=0, output=write_output(git_repo, []), root=git_repo)
    assert "L4" in state.layers


def test_two_fixes_may_answer_one_confirmed_finding(git_repo, monkeypatch):
    """Control, green before and after: a repair or a sibling's fix keeps the finding's id."""
    lite_run(git_repo, monkeypatch, uncertain=1)
    assert "L4" in record_l4(git_repo, "F-1", "F-1").layers


@pytest.mark.parametrize("lists", [{"queue": ["F-1"]}, {"deferred": ["F-1"]}],
                         ids=["queued", "deferred"])
def test_a_confirmed_finding_l3_did_not_plan_is_not_refused(git_repo, lists):
    """Control, green before and after: the ids are held to L2.5's verdicts, not to L3's plan."""
    through_l26(git_repo, ["P2"])
    plan(git_repo, **lists)
    edit(git_repo)
    assert "L4" in record_l4(git_repo, "F-1").layers
