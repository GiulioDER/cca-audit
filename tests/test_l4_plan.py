"""`record L4` answers every finding L3 planned: a finding is fixed, or declared parked with a reason.

Red 2026-12-30 for each test that is no control and names no red run of its own: with the production
files of commit e58a2a4 the refusals ended in "DID NOT RAISE", and the other tests failed at the
assertion their docstring names.
"""

from __future__ import annotations

import json

import pytest
from conftest import (
    batch_run,
    finding_id,
    findings_output,
    refute,
    verdicts_output,
    write_output,
)
from test_fix_runs import (
    closed_audit,
    deferred_through_l26,
    edit,
    fix_and_commit,
    git,
    plan,
    publish,
    record_l4,
    second_through_l26,
    start_fix,
    through_l26,
)
from test_pre_0110_followup import _no_proofs

from cca_checks import (
    deferred_offer,
    fix_queue,
    layer_checks,
    owed_proofs,
    plan_answer,
    queue_steps,
    run_close,
    run_record,
    run_start,
)
from cca_checks import pipeline_state as ps
from cca_checks.disposition_ledger import HOW_TO_CORRECT

WHY = "needs a schema change the owner has to decide"


def lite(repo, monkeypatch, priorities=("P1", "P2")):
    """A LITE run through L3 that plans every finding."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    through_l26(repo, list(priorities), tier="LITE")
    plan(repo, to_fix=[finding_id(i) for i in range(1, len(priorities) + 1)])


def second(repo, priorities=("P3", "P3"), *, to_fix=("F-1", "F-2"), queue=()):
    """The deferred run `second` of a closed no-fix run, through L3, every finding confirmed."""
    if ps.load(repo) is None and not (repo / ".claude/audits/runs/parent").exists():
        deferred_through_l26(repo, priorities)
    else:
        second_through_l26(repo, priorities)
    plan(repo, to_fix=to_fix, queue=queue)


def answer(repo, *fixed, parked=None):
    """Record an L4 that lists a fix for each of `fixed` and declares `parked`."""
    value = {"fixes": [{"fix_id": f"FIX-{f}", "finding": f} for f in fixed]}
    if parked is not None:
        value["parked"] = parked
    return run_record.record("L4", fixes=len(fixed), output=write_output(repo, value), root=repo)


def said(finding="F-2", reason=WHY):
    return {"finding": finding, "reason": reason}


def opened(repo) -> ps.PipelineState:
    state = ps.load(repo)
    assert state is not None
    return state


def finish(repo):
    """Record what the run owes after L4 and close it."""
    run_record.record("L5", detail="green", test_cmds=["python -m pytest -q"], root=repo)
    run_record.record("L5.4", detail="fix audit", source="tool", root=repo)
    if opened(repo).tier != "LITE":
        run_record.record("L5.5", detail="all SAFE", root=repo)
    run_record.record("L5.6", detail="RED", source="tool", root=repo)
    if opened(repo).tier != "LITE":
        run_record.record("L6", detail="APPROVED", root=repo)
    if git(repo, "status", "--porcelain"):
        git(repo, "commit", "-qam", "fix")
    run_close.close(root=repo)


def summary(repo, run_id):
    return json.loads((repo / ".claude/audits/runs" / run_id / "summary.json").read_text("utf-8"))


# --- record L4 --------------------------------------------------------------------------------


def test_a_deferred_run_may_not_leave_out_a_planned_finding(git_repo):
    second(git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="leaves out F-2, which L3 planned"):
        answer(git_repo, "F-1")


@pytest.mark.parametrize("value", [[], {"fixes": []}], ids=["array", "object"])
def test_an_l4_without_fixes_still_answers_the_plan(git_repo, monkeypatch, value):
    lite(git_repo, monkeypatch)
    with pytest.raises(ps.RecordRefused, match="leaves out F-1, F-2"):
        run_record.record("L4", fixes=0, output=write_output(git_repo, value), root=git_repo)


def test_a_run_of_an_older_version_answers_its_plan(git_repo):
    through_l26(git_repo, ["P1", "P2"])
    batch_run(git_repo)
    plan(git_repo, to_fix=["F-1", "F-2"])
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="leaves out F-2"):
        answer(git_repo, "F-1")


def test_a_fix_run_without_its_fix_is_sent_to_end_fix(git_repo):
    closed_audit(git_repo, ["P2"])
    start_fix(git_repo)
    with pytest.raises(ps.RecordRefused, match="the finding this run fixes.*end-fix --as blocked"):
        answer(git_repo)


def test_a_fix_run_declares_nothing_parked(git_repo):
    closed_audit(git_repo, ["P2"])
    start_fix(git_repo)
    with pytest.raises(ps.RecordRefused, match="a fix run declares nothing parked"):
        answer(git_repo, parked=[said("F-1")])


@pytest.mark.parametrize("parked, reason", [
    ([{"finding": "F-2"}], "neither value blank"),
    ([said(reason="  ")], "neither value blank"),
    ([said(), said()], "each finding once"),
    (["F-2"], "must be an array of"),
    ({"F-2": WHY}, "must be an array of"),
    ([said(), said("F-9")], "declares F-9 parked"),
    ([said("F-1"), said()], 'names F-1 in both "fixes" and "parked"'),
], ids=["no-reason", "blank", "twice", "ids", "map", "unplanned", "both"])
def test_a_declaration_that_says_too_little_is_refused(git_repo, monkeypatch, parked, reason):
    lite(git_repo, monkeypatch)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match=reason):
        answer(git_repo, "F-1", parked=parked)


def test_a_reverted_fix_stays_in_l4(git_repo):
    """The fix audit reads a revert from the entry, so outside LITE it is not swapped for a
    declaration."""
    second(git_repo)
    edit(git_repo)
    answer(git_repo, "F-1", "F-2")
    with pytest.raises(ps.RecordRefused, match=r"no longer lists the fix of F-2 \(FIX-F-2\)"):
        answer(git_repo, "F-1", parked=[said()])
    answer(git_repo, "F-1", "F-2")


def test_a_lite_fix_that_failed_may_be_declared_later(git_repo, monkeypatch):
    """Control, green before and after: LITE needs a RED proof for each entry, so the entry of a
    fix that failed makes way for a declaration."""
    lite(git_repo, monkeypatch)
    edit(git_repo)
    answer(git_repo, "F-1", "F-2")
    assert "L4" in answer(git_repo, "F-1", parked=[said()]).layers


@pytest.mark.parametrize("stored", [None, '{"to_fix": "F-1"}', '{"to_fix": ["F-1"]}'],
                         ids=["lost", "malformed", "shorter"])
def test_a_lost_plan_is_not_read_as_empty(git_repo, monkeypatch, stored):
    lite(git_repo, monkeypatch)
    path = git_repo / opened(git_repo).layers["L3"]["output"]
    path.unlink() if stored is None else path.write_text(stored, encoding="utf-8")
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="Record L3 again with the same plan"):
        answer(git_repo, "F-1")
    plan(git_repo, to_fix=["F-1", "F-2"])
    assert "L4" in answer(git_repo, "F-1", "F-2").layers


def test_an_empty_plan_takes_an_l4_without_fixes(git_repo):
    """Control, green before and after."""
    through_l26(git_repo, ["P2"])
    plan(git_repo, queue=["F-1"])
    assert "L4" in answer(git_repo).layers


def test_a_finding_l25_no_longer_confirms_needs_no_answer(git_repo, monkeypatch):
    """`record L4` takes a file that leaves out a planned finding once L2.5, recorded again, no
    longer confirms it. Red 2026-12-30 with the verdict filter taken out of
    `plan_answer._to_answer`: the last `answer` was refused, L4 leaves out F-2."""
    lite(git_repo, monkeypatch)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="leaves out F-2"):
        answer(git_repo, "F-1")
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 1, "duplicate": 0},
                      output=verdicts_output(git_repo, confirmed=1, uncertain=1), root=git_repo)
    assert "L4" in answer(git_repo, "F-1").layers


# --- where a declared finding goes ------------------------------------------------------------


def test_a_lite_run_hands_a_declared_finding_to_the_deferred_pass(git_repo, monkeypatch):
    """Red at `assert closed["pool"] == ["F-2"]`: the pool was empty."""
    lite(git_repo, monkeypatch, ("P1", "P1"))
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    finish(git_repo)
    closed = summary(git_repo, "audit")
    assert closed["pool"] == ["F-2"]
    assert closed["declared_parked"] == {"F-2": WHY}
    assert closed["prior_attempts"] == {}, "no fix was tried, so its repair budget is whole"
    offer = deferred_offer.deferred_report(root=git_repo)
    assert offer.recommendation == "RUN"
    assert [(f["id"], f["parked_reason"]) for f in offer.pool] == [("F-2", WHY)]


def test_a_deferred_run_hands_a_declared_finding_to_a_person(git_repo):
    """Red at `assert closed["human_pending"] == 1`: it was 0."""
    second(git_repo)
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    finish(git_repo)
    closed = summary(git_repo, "second")
    assert closed["human_pending"] == 1
    assert closed["declared_parked"] == {"F-2": WHY}


def test_a_deferred_batch_may_be_declared_whole(git_repo):
    """Red at `assert closed["human_pending"] == 1`: it was 0. The queued P2 still gets its fix
    run."""
    second(git_repo, ("P2", "P3"), to_fix=["F-2"], queue=["F-1"])
    answer(git_repo, parked=[said()])
    finish(git_repo)
    closed = summary(git_repo, "second")
    assert closed["human_pending"] == 1
    queue = json.loads((git_repo / ".claude/audits/runs/second/queue.json").read_text("utf-8"))
    assert [e["id"] for e in queue["entries"]] == ["F-1"]


def test_a_queued_finding_brings_the_reason_and_a_whole_budget(git_repo):
    """The assertion on `parked_reason`: the queue entry holds the declared reason in a field of its
    own, which a skip and a refresh leave as it was. Red 2026-12-30 with fix_queue.py of commit
    8f425ca, at the first assertion: `parked_reason` was None; and with a skip that also writes
    `parked_reason`, at the last one: it held 'later'."""
    through_l26(git_repo, ["P2"], run_id="parent", no_fix=True)
    run_close.close(root=git_repo)
    path = git_repo / ".claude/audits/runs/parent/summary.json"
    path.write_text(json.dumps({**summary(git_repo, "parent"), "declared_parked": {"F-1": WHY}}),
                    encoding="utf-8")
    second(git_repo, ("P2",), to_fix=(), queue=["F-1"])
    run_record.record("L6", detail="APPROVED", root=git_repo)
    run_close.close(root=git_repo)
    queue = json.loads((git_repo / ".claude/audits/runs/second/queue.json").read_text("utf-8"))
    assert queue["entries"][0].get("parked_reason") == WHY
    assert queue["entries"][0]["reason"] == ""
    assert queue["entries"][0]["retried"] is False
    queue_steps.skip(git_repo, "F-1", "later")
    queue_steps.refresh(git_repo)
    entry = fix_queue.required(git_repo, "second")["entries"][0]
    assert (entry["status"], entry["parked_reason"], entry["reason"]) == ("pending", WHY, "later")


def old_l4(repo, value):
    """Replace the stored L4 with one that an older version accepted."""
    (repo / opened(repo).layers["L4"]["output"]).write_text(json.dumps(value), encoding="utf-8")


def test_a_finding_an_older_l4_left_out_is_not_lost_at_close(git_repo, monkeypatch):
    """Red at `assert closed["pool"] == ["F-2"]`: the pool was empty."""
    lite(git_repo, monkeypatch)
    edit(git_repo)
    answer(git_repo, "F-1", "F-2")
    old_l4(git_repo, {"fixes": [{"fix_id": "FIX-1", "finding": "F-1"}], "parked": ["F-2"]})
    finish(git_repo)
    closed = summary(git_repo, "audit")
    assert closed["pool"] == ["F-2"]
    assert closed["declared_parked"] == {"F-2": plan_answer.NO_REASON}


@pytest.mark.parametrize("layer", ["L3", "L4"])
def test_close_refuses_when_a_lost_file_hides_an_unfixed_finding(git_repo, monkeypatch, layer):
    lite(git_repo, monkeypatch)
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    (git_repo / opened(git_repo).layers[layer]["output"]).unlink()
    with pytest.raises(ps.RecordRefused, match=f"cannot be closed: {layer}'s stored"):
        finish(git_repo)
    assert not (git_repo / ".claude/audits/runs/audit/summary.json").exists()


def test_a_lost_plan_recorded_again_leaves_the_checkout_on_the_fixes(git_repo):
    """Close sends a run whose L3 file is lost to `record L3`, which is refused once a fix is
    committed. Red 2026-12-30 with the two steps of `run_record._enter_l3` in their old order: the
    checkout was on `cca/second/P3-2`, which does not hold the fix."""
    publish(git_repo)
    deferred_through_l26(git_repo, ["P3"])
    plan(git_repo, to_fix=["F-1"])
    fix_and_commit(git_repo, "F-1")
    (git_repo / opened(git_repo).layers["L3"]["output"]).unlink()
    with pytest.raises(ps.RecordRefused, match="cannot be closed: L3's stored"):
        run_close.close(root=git_repo)
    with pytest.raises(ps.RecordRefused, match="cannot be recorded again after L4"):
        plan(git_repo, to_fix=["F-1"])
    assert git(git_repo, "branch", "--show-current") == "cca/second/P3"


def test_a_no_fix_run_that_recorded_a_plan_may_close(git_repo, monkeypatch):
    """The plan is one an older version recorded; `record L3` now refuses it.

    Red 2026-12-30 with `state.no_fix` taken out of `plan_answer.unfixed`: close was refused for
    an L4 such a run does not owe."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    monkeypatch.setattr(layer_checks, "_check_l3_counts", lambda *_: None)
    through_l26(git_repo, ["P1"], tier="LITE", no_fix=True)
    plan(git_repo, to_fix=["F-1"])
    run_close.close(root=git_repo)
    assert summary(git_repo, "audit")["pool"] == ["F-1"]
    assert summary(git_repo, "audit")["declared_parked"] == {}


def test_a_declared_finding_is_not_refuted_as_out_of_scope(git_repo):
    """Red 2026-12-30 with the check of `declared_parked` taken out of `_check_fp_reasons`: DID NOT
    RAISE, and the deferred run dropped a finding the first run had confirmed. The way out, red
    2026-12-30: with layer_checks.py of commit 8f425ca the message did not match the pattern. Red
    2026-12-31 with layer_checks.py of commit b771e47: the assertion on "Judge each of them again"
    failed."""
    through_l26(git_repo, ["P1"], run_id="parent", no_fix=True)
    run_close.close(root=git_repo)
    path = git_repo / ".claude/audits/runs/parent/summary.json"
    path.write_text(json.dumps({**summary(git_repo, "parent"), "declared_parked": {"F-1": WHY}}),
                    encoding="utf-8")
    run_start.start("STANDARD", "DEFERRED", parent="parent", run_id="second", root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    run_record.record("L2", counts={"unique": 1}, root=git_repo,
                      output=findings_output(git_repo, 1, priorities={"F-1": "P1"}))
    refute(git_repo, "second", "F-1")
    with pytest.raises(ps.RecordRefused,
                       match="run parent confirmed each of them and left it unfixed") as refused:
        run_record.record("L2.5", counts={"confirmed": 0, "fp": 1, "uncertain": 0, "duplicate": 0},
                          output=verdicts_output(git_repo, fp=1), root=git_repo)
    assert "Judge each of them again by the other criteria (§ Second Pass, D.4)" in str(refused.value)
    assert str(refused.value).endswith(HOW_TO_CORRECT)


# --- the red-state proof ----------------------------------------------------------------------


def test_lite_owes_no_proof_for_a_declared_finding(git_repo, monkeypatch):
    """Red at the assertion: the old answer was ["F-1", "F-2"]."""
    lite(git_repo, monkeypatch)
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    monkeypatch.chdir(git_repo)
    assert owed_proofs.lite_unproven([]) == ["F-1"]


def test_an_older_parked_list_excuses_no_proof(git_repo, monkeypatch):
    """Control, green before and after: only a declaration with a reason counts."""
    lite(git_repo, monkeypatch)
    edit(git_repo)
    answer(git_repo, "F-1", "F-2")
    old_l4(git_repo, {"fixes": [{"fix_id": "FIX-1", "finding": "F-1"}], "parked": ["F-2"]})
    monkeypatch.chdir(git_repo)
    assert owed_proofs.lite_unproven([]) == ["F-1", "F-2"]


def test_a_declared_p1_is_not_one_to_prove(git_repo, monkeypatch):
    """Red at the assertion: the old count was 2."""
    through_l26(git_repo, ["P1", "P1"])
    batch_run(git_repo)
    plan(git_repo, to_fix=["F-1", "F-2"])
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    monkeypatch.chdir(git_repo)
    assert owed_proofs.planned_p1() == 1


def test_the_zero_proof_refusal_counts_the_p1s_left_to_prove(git_repo, monkeypatch, capsys):
    """The refusal of `verify --no-proofs` names the P1s this run has to prove, without the one L4
    declares parked. Red 2026-12-30 with the tool of commit 8f425ca, at the assertion on stderr: it
    said that the disposition ledger holds 1 CONFIRMED P1 finding(s)."""
    through_l26(git_repo, ["P1", "P1"])
    batch_run(git_repo)
    plan(git_repo, to_fix=["F-1", "F-2"])
    edit(git_repo)
    answer(git_repo, "F-1", parked=[said()])
    assert _no_proofs(monkeypatch, git_repo) == 2
    assert ("zero proofs: this run has 1 CONFIRMED P1 finding(s) to prove and --parked counts 0"
            in capsys.readouterr().err)


def test_a_plan_answered_in_full_is_recorded_as_before(git_repo):
    """Control, green before and after: a bare array needs no `parked`."""
    second(git_repo)
    edit(git_repo)
    assert "L4" in record_l4(git_repo, "F-1", "F-2").layers
