"""BUG-003: L6 and `close` refuse when the L2.5 verdicts they need are lost from the disk."""

from __future__ import annotations

import json

import pytest
from conftest import _git as git
from conftest import (
    append_ledger,
    finding_id,
    findings_output,
    plan_output,
    verdicts_output,
    write_output,
)
from test_fix_runs import closed_audit, deferred_through_l26, entry, plan, start_fix
from test_fp_pipeline import POOL, acceptance, fp_row, through_l25

from cca_checks import fix_queue, layer_checks, queue_steps, run_close, run_record, run_start
from cca_checks import pipeline_state as ps

LOSSES = {
    "deleted": lambda path: path.unlink(),
    "truncated": lambda path: path.write_bytes(path.read_bytes()[:-3]),
    "false_positive_removed": lambda path: path.write_text("[]", encoding="utf-8"),
}


@pytest.fixture
def repo(git_repo):
    (git_repo / "pool.py").write_text(POOL, encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-qm", "pool")
    return git_repo


def _lose(repo, how="deleted"):
    LOSSES[how](repo / ps.load(repo).layers["L2.5"]["output"])


def _with_one_fp(repo):
    return through_l25(repo, lambda run: [fp_row(repo, run, "F-1")])


def _approve(repo, *, output=None):
    return run_record.record("L6", detail="APPROVED", output=output, root=repo)


def _fix_up_to_l6(repo):
    """Edit app.py and record L4 to L5.6 of the open run, for F-1."""
    app = repo / "app.py"
    app.write_text(app.read_text(encoding="utf-8") + "# F-1\n", encoding="utf-8")
    run_record.record("L4", fixes=1, root=repo,
                      output=write_output(repo, [{"fix_id": "FIX-0", "finding": "F-1"}]))
    run_record.record("L5", detail="green", test_cmds=["python -m pytest -q"], root=repo)
    run_record.record("L5.4", detail="fix audit", source="tool", root=repo)
    run_record.record("L5.5", detail="all SAFE", root=repo)
    run_record.record("L5.6", detail="1 RED", source="tool", root=repo)


def _confirm_again(repo):
    return run_record.record(
        "L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
        output=verdicts_output(repo, confirmed=1), root=repo)


@pytest.mark.parametrize("how, named", [
    ("deleted", "L2.5's stored file is missing or unreadable"),
    ("truncated", "L2.5's stored file is missing or unreadable"),
    ("false_positive_removed", "--fp 1 but 0 FALSE_POSITIVE"),
])
def test_approved_is_refused_when_the_verdicts_are_lost(repo, how, named):
    """Invariant: an APPROVED L6 is judged against the verdicts L2.5 recorded, so a stored file
    that is gone, unreadable or short of its counts never reads as "no false positives".

    Red 2026-12-30: with `cca_checks/false_positives.py` of commit cf63c76, all three cases failed
    at `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    _with_one_fp(repo)
    _lose(repo, how)
    with pytest.raises(ps.RecordRefused) as refused:
        _approve(repo)
    assert named in str(refused.value)
    assert "L6" not in ps.load(repo).layers


def test_recording_the_layers_again_ends_in_an_accepted_l6(repo):
    """Invariant: what the refusal of an audit run says to do finishes the run, with the
    architect's decision asked for again.

    Red 2026-12-30: with `cca_checks/false_positives.py` of commit cf63c76, it failed at the first
    `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    _with_one_fp(repo)
    _lose(repo)
    with pytest.raises(ps.RecordRefused) as refused:
        _approve(repo)
    assert "record L2.5 again, then each later layer this run owes" in str(refused.value)
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 1, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(repo, fp=1), root=repo)
    run_record.record("L2.6", source="tool", root=repo)
    run_record.record("L3", counts={"to_fix": 0, "deferred": 0}, output=plan_output(repo), root=repo)
    with pytest.raises(ps.RecordRefused, match="needs --output"):
        _approve(repo)
    state = _approve(repo, output=write_output(repo, acceptance(F_1="ACCEPT")))
    assert ps.outstanding(state, repo) == []


def test_a_fix_run_is_told_to_abort_and_continue(git_repo):
    """Invariant: a fix run at L6 cannot record L2.5 again over its edits, so the refusal names
    a way that works there, and following it ends in an accepted L6.

    Red 2026-12-30: with `cca_checks/false_positives.py` of commit cf63c76, it failed at the first
    `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    _fix_up_to_l6(git_repo)
    _lose(git_repo)
    with pytest.raises(ps.RecordRefused) as refused:
        _approve(git_repo)
    told = str(refused.value)
    assert "L2.5's stored file is missing or unreadable" in told
    assert "record L2.5 again" not in told
    assert "pipeline abort --reason" in told and "/audit-fix continue" in told
    assert "revert its edits and start again" in told

    append_ledger(git_repo, "fix-F-1", 1)
    with pytest.raises(ps.RecordRefused, match="L2.5 cannot be recorded: app.py changed"):
        _confirm_again(git_repo)

    run_close.abort("the stored L2.5 was lost", root=git_repo)
    git(git_repo, "checkout", "--", "app.py")
    queue_steps.refresh(git_repo)
    assert entry(git_repo)["status"] == "pending"
    run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=git_repo)
    _fix_up_to_l6(git_repo)
    assert ps.outstanding(_approve(git_repo), git_repo) == []


def test_a_deferred_run_with_fixes_is_told_to_abort(git_repo):
    """Invariant: a deferred run that recorded its fixes is not sent back to L2.5, which it could
    record but not follow with L3 while their edits are in the tree.

    Red 2026-12-30: with `cca_checks/false_positives.py` of commit cf63c76, it failed at the first
    `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    deferred_through_l26(git_repo, ["P3"])
    plan(git_repo, to_fix=["F-1"])
    _fix_up_to_l6(git_repo)
    _lose(git_repo)
    with pytest.raises(ps.RecordRefused) as refused:
        _approve(git_repo)
    assert "record L2.5 again" not in str(refused.value)
    assert "pipeline abort --reason" in str(refused.value)
    _confirm_again(git_repo)
    run_record.record("L2.6", source="tool", root=git_repo)
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded again after L4"):
        plan(git_repo, to_fix=["F-1"])


@pytest.mark.parametrize("verdict", ["REVISE", "BLOCKED"])
def test_a_verdict_with_decisions_needs_the_verdicts_too(repo, verdict):
    """Invariant: a file of decisions is held to L2.5's false positives whatever the verdict, and
    lost verdicts are named as the reason, not the architect's file.

    Red 2026-12-30: with `cca_checks/false_positives.py` of commit cf63c76, both cases failed at
    the assertion on the text: the refusal was "L6 accepts or rejects F-1, which L2.5 did not mark
    FALSE_POSITIVE".
    """
    _with_one_fp(repo)
    _lose(repo)
    with pytest.raises(ps.RecordRefused) as refused:
        run_record.record("L6", detail=verdict, root=repo,
                          output=write_output(repo, acceptance(F_1="ACCEPT")))
    assert "L2.5's stored file is missing or unreadable" in str(refused.value)


def test_intact_verdicts_still_accept_the_decisions(repo):
    """Control: with the stored file as recorded, APPROVED with its decision is accepted. It
    passes before and after the check, so it has no red proof of its own.
    """
    state = _with_one_fp(repo)
    stored = repo / ".claude" / "audits" / "runs" / state.run_id / "L2.5.json"
    assert json.loads(stored.read_bytes()) == [{"id": "F-1", "verdict": "FALSE_POSITIVE"}]
    after = _approve(repo, output=write_output(repo, acceptance(F_1="ACCEPT")))
    assert after.layers["L6"]["detail"] == "APPROVED"


@pytest.mark.parametrize("verdict", ["REVISE", "BLOCKED"])
def test_a_verdict_that_decides_nothing_needs_no_verdicts(repo, verdict):
    """Control: REVISE or BLOCKED with no file decides no false positive, so it is accepted even
    over a lost file. It passes before and after the check, so it has no red proof of its own.
    """
    _with_one_fp(repo)
    _lose(repo)
    state = run_record.record("L6", detail=verdict, root=repo)
    assert state.layers["L6"]["detail"] == verdict


#: A run whose pool comes from L2.5: its tier, whether it is no-fix, the priority of each finding,
#: the L2.5 counts, the ids L3 queues, and the pool it must leave.
POOLED = {
    "standard": ("STANDARD", False, ["P3"], {"unverified": 1}, [], ["F-1"]),
    "fast_with_a_queue": ("FAST", False, ["P1", "P2"], {"confirmed": 1, "unverified": 1},
                          ["F-1"], ["F-2"]),
    "lite": ("LITE", False, ["P3"], {"unverified": 1}, [], ["F-1"]),
    "no_fix": ("STANDARD", True, ["P2"], {"confirmed": 1}, [], ["F-1"]),
}


def _judge_to_the_end(repo, case):
    """Record L2.5 and every layer after it that the open run of `case` owes."""
    tier, no_fix, _, given, queue, _ = POOLED[case]
    counts = {"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0, **given}
    run_record.record("L2.5", counts=counts, output=verdicts_output(repo, **given), root=repo)
    if tier == "STANDARD":
        run_record.record("L2.6", source="tool", root=repo)
    if not no_fix:
        plan(repo, queue=queue)
        if tier != "LITE":
            _approve(repo)


def _ready_to_close(repo, case):
    tier, no_fix, priorities, given, _, _ = POOLED[case]
    run_start.start(tier, no_fix=no_fix, run_id="audit", root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    wanted = {finding_id(i): p for i, p in enumerate(priorities, 1)}
    run_record.record("L2", counts={"unique": len(priorities)}, root=repo,
                      output=findings_output(repo, len(priorities), priorities=wanted))
    if tier == "STANDARD":
        append_ledger(repo, "audit", given.get("confirmed", 0))
    _judge_to_the_end(repo, case)
    assert ps.outstanding(ps.load(repo), repo) == []


def _pool(repo):
    path = repo / ".claude" / "audits" / "runs" / "audit" / "summary.json"
    return json.loads(path.read_text(encoding="utf-8"))["pool"] if path.exists() else None


@pytest.mark.parametrize("case", POOLED)
def test_close_is_refused_when_the_pool_is_lost_and_the_remedy_keeps_it(git_repo, monkeypatch, case):
    """Invariant: `close` does not drop a finding L2.5 left to a later pass when the file is lost.
    The run stays open with no queue and no summary written, and what the refusal says to do before
    L4 closes it with the finding in its pool.

    Red 2026-12-30: with `cca_checks/run_close.py` of commit cf63c76, all four cases failed at
    `pytest.raises`, "DID NOT RAISE RecordRefused".
    """
    monkeypatch.chdir(git_repo)
    _ready_to_close(git_repo, case)
    _lose(git_repo)
    with pytest.raises(ps.RecordRefused) as refused:
        run_close.close(root=git_repo)
    told = str(refused.value)
    assert "this run cannot be closed" in told
    assert "record L2.5 again, then each later layer this run owes" in told
    assert ps.load(git_repo) is not None
    assert _pool(git_repo) is None and fix_queue.load(git_repo, "audit") is None

    _judge_to_the_end(git_repo, case)
    assert run_close.close(root=git_repo) is not None
    assert _pool(git_repo) == POOLED[case][-1]


def test_a_refused_close_after_l4_keeps_the_fixes(git_repo, monkeypatch):
    """Invariant: the way out of a refused close keeps the fixes. Following it, the edits outlive the
    abort and a new run audits them from the commit before.

    Red 2026-12-30: with the refusal of `close` sharing the text of L6 after L4, it failed at
    `assert "revert" not in told ...`: the text held "revert its edits and start again (a fix run
    with `/audit-fix continue`)".
    """
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    run_start.start("LITE", run_id="audit", root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    run_record.record("L2", counts={"unique": 2}, root=git_repo,
                      output=findings_output(git_repo, 2, priorities={"F-2": "P3"}))
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0,
                                      "unverified": 1},
                      output=verdicts_output(git_repo, confirmed=1, unverified=1), root=git_repo)
    plan(git_repo, to_fix=["F-1"])
    _fix_up_to_l6(git_repo)
    assert ps.outstanding(ps.load(git_repo), git_repo) == []
    _lose(git_repo)
    with pytest.raises(ps.RecordRefused) as refused:
        run_close.close(root=git_repo)
    told = str(refused.value)
    assert "this run cannot be closed" in told and "pipeline abort --reason" in told
    assert "revert" not in told and "/audit-fix continue" not in told
    assert "keep its fixes" in told and "/audit-fix commit <N>" in told

    before = git(git_repo, "rev-parse", "HEAD")
    run_close.abort("the stored L2.5 was lost", root=git_repo)
    assert "# F-1" in (git_repo / "app.py").read_text(encoding="utf-8")
    git(git_repo, "commit", "-qam", "fix")
    again = run_start.start("LITE", run_id="again", base="HEAD~1", root=git_repo)
    assert again.base_commit == before


@pytest.mark.parametrize("case", POOLED)
def test_close_keeps_the_pool_of_an_intact_run(git_repo, monkeypatch, case):
    """Control: with the stored file as recorded, the same runs close with the finding in their
    pool. It passes before and after the check, so it has no red proof of its own.
    """
    monkeypatch.chdir(git_repo)
    _ready_to_close(git_repo, case)
    assert run_close.close(root=git_repo) is not None
    assert _pool(git_repo) == POOLED[case][-1]


def test_a_committed_fix_run_closes_without_the_file(git_repo):
    """Control: a fix run leaves nothing to a later pass, so losing its L2.5 after the commit does
    not keep it open. It passes before and after the check, so it has no red proof of its own.
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    _fix_up_to_l6(git_repo)
    _approve(git_repo)
    git(git_repo, "commit", "-qam", "fix")
    _lose(git_repo)
    assert run_close.close(root=git_repo) is not None
    assert entry(git_repo)["status"] == "committed"
