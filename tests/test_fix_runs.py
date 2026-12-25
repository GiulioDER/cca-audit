"""One run per bug: the audit run that ends with a queue, and the fix run of one queued finding."""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import (
    append_ledger,
    batch_run,
    finding_id,
    findings_output,
    verdicts_output,
    write_output,
)

from cca_checks import fix_queue
from cca_checks import pipeline_state as ps


def through_l26(repo, priorities, *, tier="STANDARD", run_id="audit", uncertain=0, **start):
    """An audit run whose findings F-1, F-2, ... have `priorities` and are all CONFIRMED, but
    for the last `uncertain`, recorded up to the layer before L3."""
    total = len(priorities)
    confirmed = total - uncertain
    wanted = {finding_id(i): p for i, p in enumerate(priorities, 1)}
    ps.start(tier, run_id=run_id, root=repo, **start)
    ps.record("L1", output=write_output(repo), root=repo)
    ps.record("L2", counts={"unique": total},
              output=findings_output(repo, total, priorities=wanted), root=repo)
    if tier not in ("FAST", "LITE"):
        append_ledger(repo, run_id, confirmed)
        append_ledger(repo, run_id, uncertain, verdict="UNCERTAIN")
    ps.record("L2.5", counts={"confirmed": confirmed, "fp": 0, "uncertain": uncertain,
                              "duplicate": 0},
              output=verdicts_output(repo, confirmed=confirmed, uncertain=uncertain), root=repo)
    if tier not in ("FAST", "LITE"):
        ps.record("L2.6", detail="0 cells", source="tool", root=repo)


def plan(repo, *, to_fix=(), queue=(), deferred=()):
    """Record L3 with exactly these ids; the plan names `queue` like any other list."""
    return ps.record(
        "L3", counts={"to_fix": len(to_fix), "queue": len(queue), "deferred": len(deferred)},
        output=write_output(repo, {"to_fix": list(to_fix), "queue": list(queue),
                                   "deferred": list(deferred)}), root=repo)


def closed_audit(repo, priorities=("P2",), *, queue=None, deferred=(), run_id="audit", **start):
    """A closed audit run that queued `queue` (every finding by default)."""
    through_l26(repo, priorities, run_id=run_id, **start)
    ids = [finding_id(i) for i in range(1, len(priorities) + 1)]
    plan(repo, queue=ids if queue is None else queue, deferred=deferred)
    ps.record("L6", detail="APPROVED", root=repo)
    ps.close(root=repo)
    return fix_queue.load(repo, run_id)


# --- the audit run ----------------------------------------------------------------------------


@pytest.mark.parametrize("priority", ["P1", "P2", "P3"])
def test_an_audit_run_fixes_nothing_itself(git_repo, priority):
    """Red proof: with that refusal in `_check_counts` disabled, the P3 case `DID NOT RAISE
    RecordRefused`; before the change all three cases did.
    """
    through_l26(git_repo, [priority])
    with pytest.raises(ps.RecordRefused, match="fixes nothing itself"):
        plan(git_repo, to_fix=["F-1"])


def test_a_run_opened_by_an_older_version_keeps_the_batch_plan(git_repo):
    """Red proof: with `_queues` ignoring `per_bug`, the plan of the older run was refused."""
    through_l26(git_repo, ["P2"])
    batch_run(git_repo)
    assert plan(git_repo, to_fix=["F-1"]).layers["L3"]["counts"]["to_fix"] == 1


def test_an_older_run_has_no_queue(git_repo):
    """Red proof: with the `--queue` refusal in `_check_counts` disabled, `DID NOT RAISE
    RecordRefused`.
    """
    through_l26(git_repo, ["P2"])
    batch_run(git_repo)
    with pytest.raises(ps.RecordRefused, match="--queue"):
        plan(git_repo, queue=["F-1"])


def test_every_confirmed_finding_is_queued_or_deferred(git_repo):
    """Red proof: with `!=` as `>` in the L3 sum of `_check_counts`, `DID NOT RAISE
    RecordRefused`.
    """
    through_l26(git_repo, ["P2", "P2"])
    with pytest.raises(ps.RecordRefused, match="queues 1"):
        plan(git_repo, queue=["F-1"])
    plan(git_repo, queue=["F-1", "F-2"])


def test_a_p3_cannot_be_queued(git_repo):
    """Red proof: with that check of `_check_queue_priorities` disabled, `DID NOT RAISE
    RecordRefused`.
    """
    through_l26(git_repo, ["P2", "P3"])
    with pytest.raises(ps.RecordRefused, match=r"queues F-2 \(P3\)"):
        plan(git_repo, queue=["F-1", "F-2"])


def test_a_finding_is_in_one_list_only(git_repo):
    """Red proof: with `l3_plan` accepting an id twice, `DID NOT RAISE RecordRefused`."""
    through_l26(git_repo, ["P2", "P2"])
    with pytest.raises(ps.RecordRefused, match="F-1 in more than one list"):
        plan(git_repo, queue=["F-1"], deferred=["F-1"])


def test_an_audit_run_with_a_queue_owes_l6_and_no_fix_layer(git_repo):
    """Red proof: with `_fixes_planned` counting the queue as planned fixes, L4 and L5 were
    required.
    """
    through_l26(git_repo, ["P2", "P1"])
    state = plan(git_repo, queue=["F-1", "F-2"])
    required = ps.required_layers(state, git_repo)
    assert "L6" in required and "L4" not in required and "L5" not in required
    ps.record("L6", detail="APPROVED", root=git_repo)
    ps.close(root=git_repo)
    queue = fix_queue.load(git_repo, "audit")
    assert queue is not None
    assert [(e["id"], e["priority"], e["status"]) for e in queue["entries"]] == [
        ("F-2", "P1", "pending"), ("F-1", "P2", "pending")]


def test_an_audit_that_queued_nothing_leaves_no_queue(git_repo):
    """Red proof: without the early return in `_write_queue`, an empty queue was written."""
    assert closed_audit(git_repo, ["P2"], queue=[], deferred=["F-1"]) is None


def test_the_queue_remembers_no_pr(git_repo):
    """Red proof: with `_write_queue` passing `no_pr=False`, the queue read False."""
    queue = closed_audit(git_repo, no_pr=True)
    assert queue is not None and queue["no_pr"] is True


def test_queued_findings_are_not_in_the_deferred_pool(git_repo):
    """Red proof: with `pool_ids` taking every list of the plan, the pool was `['F-1', 'F-2']`."""
    closed_audit(git_repo, ["P2", "P3"], queue=["F-1"], deferred=["F-2"])
    summary = git_repo / ".claude" / "audits" / "runs" / "audit" / "summary.json"
    assert json.loads(summary.read_text(encoding="utf-8"))["pool"] == ["F-2"]


def test_a_new_audit_is_refused_while_a_queue_has_pending_findings(git_repo):
    """Red proof: with `_refuse_over_open_queue` never refusing, `DID NOT RAISE RecordRefused`."""
    closed_audit(git_repo)
    with pytest.raises(ps.RecordRefused, match="audit-fix continue.*queue stop"):
        ps.start("STANDARD", root=git_repo)
    for status in ("fixing", "committed", "waiting"):
        fix_queue.move(git_repo, "audit", "F-1", status)
    assert ps.start("STANDARD", root=git_repo).mode == "DIFF"


def test_a_damaged_queue_refuses_a_new_audit_by_name(git_repo):
    """Red proof: with `_refuse_over_open_queue` reading a damaged file as no queue, `DID NOT
    RAISE RecordRefused`.
    """
    closed_audit(git_repo)
    fix_queue.path(git_repo, "audit").write_text("{", encoding="utf-8")
    with pytest.raises(ps.RecordRefused, match=r"audit/queue\.json"):
        ps.start("STANDARD", root=git_repo)


def test_the_fixer_may_not_edit_a_run_that_only_queues(git_repo):
    """Red proof: without that rule in `edit_reasons`, no reason came back."""
    through_l26(git_repo, ["P2"])
    state = plan(git_repo, queue=["F-1"])
    reasons = ps.core.edit_reasons(git_repo, state.to_json(), "fixer", git_repo / "app.py")
    assert reasons and "fix run" in reasons[0]


# --- the deferred run -------------------------------------------------------------------------


def deferred_through_l26(repo, priorities):
    """A no-fix audit confirmed `priorities`; its deferred run confirms them again."""
    through_l26(repo, priorities, run_id="parent", no_fix=True)
    ps.close(root=repo)
    ids = [finding_id(i) for i in range(1, len(priorities) + 1)]
    wanted = dict(zip(ids, priorities, strict=True))
    ps.start("STANDARD", "DEFERRED", parent="parent", run_id="second", root=repo)
    ps.record("L1", output=write_output(repo), root=repo)
    ps.record("L2", counts={"unique": len(ids)},
              output=findings_output(repo, len(ids), priorities=wanted), root=repo)
    append_ledger(repo, "second", len(ids))
    ps.record("L2.5", counts={"confirmed": len(ids), "fp": 0, "uncertain": 0, "duplicate": 0},
              output=verdicts_output(repo, confirmed=len(ids)), root=repo)
    ps.record("L2.6", detail="0 cells", source="tool", root=repo)


def fix_and_commit(repo, finding, *, message="fix"):
    """Edit app.py, record L4 to L6 for `finding`, and commit."""
    app = pathlib.Path(repo) / "app.py"
    app.write_text(app.read_text(encoding="utf-8") + f"# {finding}\n", encoding="utf-8")
    ps.record("L4", fixes=1, output=write_output(repo, [{"fix_id": "FIX-0", "finding": finding}]),
              root=repo)
    ps.record("L5", detail="green", root=repo)
    ps.record("L5.4", detail="fix audit", source="tool", root=repo)
    ps.record("L5.5", detail="all SAFE", root=repo)
    ps.record("L5.6", detail="1 RED", source="tool", root=repo)
    ps.record("L6", detail="APPROVED", root=repo)
    git(repo, "commit", "-qam", message)
    return git(repo, "rev-parse", "HEAD")


def git(repo, *args) -> str:
    from conftest import _git
    return _git(repo, *args)


def test_a_deferred_run_fixes_its_p3_and_queues_the_rest(git_repo):
    """Red proof: with the P1 and P2 check of `_check_queue_priorities` disabled, `DID NOT RAISE
    RecordRefused`.
    """
    deferred_through_l26(git_repo, ["P2", "P3"])
    with pytest.raises(ps.RecordRefused, match=r"plans F-1 \(P2\)"):
        plan(git_repo, to_fix=["F-1", "F-2"])
    plan(git_repo, to_fix=["F-2"], queue=["F-1"])
    commit = fix_and_commit(git_repo, "F-2")
    ps.close(root=git_repo)
    queue = fix_queue.load(git_repo, "second")
    assert queue is not None
    assert [(e["id"], e["status"], e["commit"], e["fix_run"]) for e in queue["entries"]] == [
        ("P3", "committed", commit, "second"), ("F-1", "pending", None, None)]


def test_a_deferred_run_that_committed_nothing_has_no_p3_entry(git_repo):
    """Red proof: with `_write_queue` giving every deferred run the batch entry, the ids were
    `['P3', 'F-1']`.
    """
    deferred_through_l26(git_repo, ["P2"])
    plan(git_repo, queue=["F-1"])
    ps.record("L6", detail="APPROVED", root=git_repo)
    ps.close(root=git_repo)
    queue = fix_queue.load(git_repo, "second")
    assert queue is not None and [e["id"] for e in queue["entries"]] == ["F-1"]
