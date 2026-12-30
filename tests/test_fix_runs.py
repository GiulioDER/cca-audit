"""One run per bug: the audit run that ends with a queue, and the fix run of one queued finding."""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import (
    PARKED_ATTEMPTS,
    append_ledger,
    batch_run,
    finding_id,
    findings_output,
    refute,
    verdicts_output,
    write_output,
)

from cca_checks import deferred_offer, fix_queue, fix_runs, run_close, run_record, run_start
from cca_checks import pipeline_state as ps
from cca_checks.fixaudit_record import caps
from cca_checks.plugin.tools import cca_tautology_check as tc


def through_l26(repo, priorities, *, tier="STANDARD", run_id="audit", uncertain=0, **start):
    """An audit run whose findings F-1, F-2, ... have `priorities` and are all CONFIRMED, but
    for the last `uncertain`, recorded up to the layer before L3."""
    total = len(priorities)
    confirmed = total - uncertain
    wanted = {finding_id(i): p for i, p in enumerate(priorities, 1)}
    run_start.start(tier, run_id=run_id, root=repo, **start)
    if start.get("mode") == "HUNT":
        run_record.record("L0.4", detail="PASS", root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": total},
                      output=findings_output(repo, total, priorities=wanted), root=repo)
    if tier not in ("FAST", "LITE"):
        append_ledger(repo, run_id, confirmed)
        append_ledger(repo, run_id, uncertain, verdict="UNCERTAIN")
    run_record.record("L2.5", counts={"confirmed": confirmed, "fp": 0, "uncertain": uncertain,
                                      "duplicate": 0},
                      output=verdicts_output(repo, confirmed=confirmed, uncertain=uncertain), root=repo)
    if tier not in ("FAST", "LITE"):
        run_record.record("L2.6", detail="0 cells", source="tool", root=repo)


def plan(repo, *, to_fix=(), queue=(), deferred=()):
    """Record L3 with exactly these ids; the plan names `queue` like any other list."""
    return run_record.record(
        "L3", counts={"to_fix": len(to_fix), "queue": len(queue), "deferred": len(deferred)},
        output=write_output(repo, {"to_fix": list(to_fix), "queue": list(queue),
                                   "deferred": list(deferred)}), root=repo)


def closed_audit(repo, priorities=("P2",), *, queue=None, deferred=(), run_id="audit", **start):
    """A closed audit run that queued `queue` (every finding by default)."""
    through_l26(repo, priorities, run_id=run_id, **start)
    ids = [finding_id(i) for i in range(1, len(priorities) + 1)]
    plan(repo, queue=ids if queue is None else queue, deferred=deferred)
    run_record.record("L6", detail="APPROVED", root=repo)
    run_close.close(root=repo)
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
    run_record.record("L6", detail="APPROVED", root=git_repo)
    run_close.close(root=git_repo)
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
        run_start.start("STANDARD", root=git_repo)
    for status in ("fixing", "committed", "waiting"):
        fix_queue.move(git_repo, "audit", "F-1", status)
    assert run_start.start("STANDARD", root=git_repo).mode == "DIFF"


def test_a_damaged_queue_refuses_a_new_audit_by_name(git_repo):
    """Red proof: with `_refuse_over_open_queue` reading a damaged file as no queue, `DID NOT
    RAISE RecordRefused`.
    """
    closed_audit(git_repo)
    fix_queue.path(git_repo, "audit").write_text("{", encoding="utf-8")
    with pytest.raises(ps.RecordRefused, match=r"audit/queue\.json"):
        run_start.start("STANDARD", root=git_repo)


def test_the_fixer_may_not_edit_a_run_that_only_queues(git_repo):
    """Red proof: without that rule in `edit_reasons`, no reason came back."""
    through_l26(git_repo, ["P2"])
    state = plan(git_repo, queue=["F-1"])
    reasons = ps.core.edit_reasons(git_repo, state.to_json(), "fixer", git_repo / "app.py")
    assert reasons and "fix run" in reasons[0]


# --- the deferred run -------------------------------------------------------------------------


def deferred_through_l26(repo, priorities, **start):
    """A no-fix audit confirmed `priorities`; its deferred run confirms them again."""
    through_l26(repo, priorities, run_id="parent", no_fix=True, **start)
    run_close.close(root=repo)
    second_through_l26(repo, priorities)


def second_through_l26(repo, priorities):
    """The deferred run `second` of the closed run `parent` confirms `priorities`."""
    ids = [finding_id(i) for i in range(1, len(priorities) + 1)]
    wanted = dict(zip(ids, priorities, strict=True))
    run_start.start("STANDARD", "DEFERRED", parent="parent", run_id="second", root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": len(ids)},
                      output=findings_output(repo, len(ids), priorities=wanted), root=repo)
    append_ledger(repo, "second", len(ids))
    run_record.record("L2.5", counts={"confirmed": len(ids), "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=len(ids)), root=repo)
    run_record.record("L2.6", detail="0 cells", source="tool", root=repo)


def fix_and_commit(repo, finding, *, message="fix"):
    """Edit app.py, record L4 to L6 for `finding`, and commit."""
    app = pathlib.Path(repo) / "app.py"
    app.write_text(app.read_text(encoding="utf-8") + f"# {finding}\n", encoding="utf-8")
    run_record.record("L4", fixes=1, output=write_output(repo, [{"fix_id": "FIX-0", "finding": finding}]),
                      root=repo)
    run_record.record("L5", detail="green", test_cmds=["python -m pytest -q"], root=repo)
    run_record.record("L5.4", detail="fix audit", source="tool", root=repo)
    run_record.record("L5.5", detail="all SAFE", root=repo)
    run_record.record("L5.6", detail="1 RED", source="tool", root=repo)
    run_record.record("L6", detail="APPROVED", root=repo)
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
    run_close.close(root=git_repo)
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
    run_record.record("L6", detail="APPROVED", root=git_repo)
    run_close.close(root=git_repo)
    queue = fix_queue.load(git_repo, "second")
    assert queue is not None and [e["id"] for e in queue["entries"]] == ["F-1"]


# --- opening a fix run ------------------------------------------------------------------------


def publish(repo) -> str:
    """Make the audited commit the tip of the remote's default branch."""
    git(repo, "branch", "-M", "master")
    git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")
    return git(repo, "rev-parse", "HEAD")


def start_fix(repo, finding="F-1", *, parent="audit", **over):
    return run_start.start("", "FIX", parent=parent, finding=finding, run_id=f"fix-{finding}", root=repo,
                           **over)


def commit_fix(repo, finding) -> str:
    """The open fix run of `finding`, fixed, committed and closed."""
    sha = fix_and_commit(repo, finding)
    run_close.close(root=repo)
    return sha


def test_a_fix_run_carries_the_audit_up_to_l3(git_repo):
    """Red 2026-12-25: with `_judges_cells` in the gate core ignoring the mode, the run owed
    L2.6, not L4.
    """
    base = publish(git_repo)
    closed_audit(git_repo, ["P2", "P1"])
    state = start_fix(git_repo, "F-2")
    assert (state.tier, state.mode, state.finding, state.base_commit) == (
        "STANDARD", "FIX", "F-2", base)
    assert set(state.layers) == {"L1", "L2", "L2.5", "L3"}
    assert all(e["detail"] == "carried from audit" for e in state.layers.values())
    stored = ps._stored_json(state, "L2", git_repo)
    assert isinstance(stored, list) and [f["id"] for f in stored] == ["F-2"]
    assert state.prefix_tree == state.base_tree is not None
    tree = ps.current_tree(state, git_repo)
    assert ps.core.next_owed(state.to_json(), tree) == "L4"
    assert "L2.6" not in ps.required_layers(state, git_repo)
    queue = fix_queue.load(git_repo, "audit")
    assert queue is not None and queue["landing"] == "pr"
    entry = fix_queue.entry_of(queue, "F-2")
    assert (entry["status"], entry["fix_run"], entry["branch"], entry["base"]) == (
        "fixing", "fix-F-2", "cca/audit/F-2", base)
    assert git(git_repo, "branch", "--show-current") == "cca/audit/F-2"


def test_a_changed_file_owes_a_new_verdict_and_then_the_plan_follows(git_repo):
    """Red 2026-12-25: with `_same_file` always true, L2.5 and L3 were carried over a changed
    file.
    """
    publish(git_repo)
    closed_audit(git_repo)
    (git_repo / "app.py").write_text("x = 9\n", encoding="utf-8")
    git(git_repo, "commit", "-qam", "someone else's change")
    publish(git_repo)
    state = start_fix(git_repo)
    assert set(state.layers) == {"L1", "L2"}
    append_ledger(git_repo, "fix-F-1", 1)
    state = run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
                              output=verdicts_output(git_repo, confirmed=1), root=git_repo)
    assert state.layers["L3"]["counts"] == {"to_fix": 1}
    assert ps.core.next_owed(state.to_json(), ps.current_tree(state, git_repo)) == "L4"


def test_a_finding_whose_code_moved_on_gets_stale_and_no_plan(git_repo):
    """Red 2026-12-25: with `record` carrying the plan after any L2.5, L3 was there for a STALE
    finding.
    """
    publish(git_repo)
    closed_audit(git_repo)
    (git_repo / "app.py").write_text("x = 9\n", encoding="utf-8")
    git(git_repo, "commit", "-qam", "someone else's change")
    publish(git_repo)
    start_fix(git_repo)
    append_ledger(git_repo, "fix-F-1", 1, verdict="STALE")
    state = run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0,
                                              "stale": 1},
                              output=verdicts_output(git_repo, stale=1), root=git_repo)
    assert "L3" not in state.layers


def judged_again_after(repo, mode):
    """A `mode` audit, its deferred run and the fix run of F-2, each opened by its own command, on
    a branch with changes of its own. The fix of F-1 changed app.py, so F-2 owes a new verdict."""
    publish(repo)
    git(repo, "switch", "-qc", "feature")
    edit(repo, "# the feature\n")
    git(repo, "commit", "-qam", "feature")
    deferred_through_l26(repo, ["P2", "P2"], mode=mode)
    plan(repo, queue=["F-1", "F-2"])
    run_record.record("L6", detail="APPROVED", root=repo)
    run_close.close(root=repo)
    start_fix(repo, parent="second")
    commit_fix(repo, "F-1")
    state = start_fix(repo, "F-2", parent="second")
    assert state.mode == "FIX" and "L2.5" not in state.layers


def refute_f2(repo, reason="out_of_scope"):
    """Record L2.5 of the open fix run of F-2, a FALSE_POSITIVE for `reason`."""
    refute(repo, "fix-F-2", "F-2", reason=reason)
    return run_record.record(
        "L2.5", counts={"confirmed": 0, "fp": 1, "uncertain": 0, "duplicate": 0},
        output=verdicts_output(repo, fp=1, ids=["F-2"]), root=repo)


def test_a_fix_run_two_runs_after_a_hunt_refuses_out_of_scope(git_repo):
    """Invariant: what decides whether out_of_scope is a valid reason is the run the chain began
    with, not the direct parent, so a hunt's finding is held to it in HUNT, DEFERRED, FIX too, and
    the refusal names the hunt.

    Red 2026-12-29: with `layer_checks.py` of 9b9aa76, failed with `DID NOT RAISE RecordRefused`.
    """
    judged_again_after(git_repo, "HUNT")
    with pytest.raises(ps.RecordRefused, match=r"is or follows a hunt \(parent\)"):
        refute_f2(git_repo)


def test_a_fix_run_two_runs_after_a_diff_audit_may_give_out_of_scope(git_repo):
    """Control for the case above: a chain that began with a DIFF audit has a diff to be out of.

    Nonbehavioral control: it passes before and after the change, so it has no red proof.
    """
    judged_again_after(git_repo, "DIFF")
    assert refute_f2(git_repo).layers["L2.5"]["counts"]["fp"] == 1


@pytest.mark.parametrize("run_id, change, match", [
    ("parent", None, "run parent, which run second follows, has no readable summary"),
    ("parent", {"mode": None}, "run parent gives no known mode"),
    ("second", {"parent": None}, "run second does not name the run it follows"),
    ("second", {"parent": "fix-F-2"}, "run second leads back to run fix-F-2"),
])
def test_a_broken_chain_refuses_out_of_scope_and_nothing_else(git_repo, run_id, change, match):
    """Invariant: when a link of the chain cannot be followed, the run it began with is unknown and
    may be a hunt, so out_of_scope is refused with the repair; a run that gives another reason is
    not turned away.

    Red 2026-12-29: with `layer_checks.py` of 9b9aa76, all four cases failed with `DID NOT RAISE RecordRefused`.
    """
    judged_again_after(git_repo, "HUNT")
    path = git_repo / ".claude" / "audits" / "runs" / run_id / "summary.json"
    if change is None:
        path.unlink()
    else:
        summary = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**summary, **change}), encoding="utf-8")
    ledger = git_repo / ps.LEDGER
    before = ledger.read_bytes()
    with pytest.raises(ps.RecordRefused, match=f"{match}.*restore that summary.*UNCERTAIN"):
        refute_f2(git_repo)
    ledger.write_bytes(before)
    assert refute_f2(git_repo, reason="not_real").layers["L2.5"]["counts"]["fp"] == 1


def test_the_carried_layers_are_not_recorded_by_hand(git_repo):
    """Red 2026-12-25: with the refusal of carried layers in `record` disabled, `DID NOT RAISE`."""
    closed_audit(git_repo)
    start_fix(git_repo)
    with pytest.raises(ps.RecordRefused, match="carried over from audit run audit"):
        run_record.record("L2", counts={"unique": 1}, output=findings_output(git_repo, 1), root=git_repo)


@pytest.mark.parametrize("spoil, finding, why", [
    ("dirty", "F-1", r"uncommitted changes \(notes\.txt\)"),
    ("", "F-2", "not next in the fix queue.*the next one is F-1"),
    ("paused", "F-1", "was paused"),
    ("stopped", "F-1", "was stopped"),
    ("open", "F-1", "already open"),
])
def test_start_refuses_and_changes_nothing(git_repo, spoil, finding, why):
    """Red 2026-12-25: with, in turn, the uncommitted work check, the test for the next id, the
    paused and the stopped queue dropped from `fix_runs`, the matching case `DID NOT RAISE`.
    The open run case is a control: that refusal is older than fix runs.
    """
    publish(git_repo)
    closed_audit(git_repo, ["P2", "P2"])
    if spoil == "dirty":
        (git_repo / "notes.txt").write_text("mine\n", encoding="utf-8")
    elif spoil == "paused":
        fix_queue.pause(git_repo, "audit", "lunch")
    elif spoil == "stopped":
        fix_queue.stop(git_repo, "audit", "enough")
    elif spoil == "open":
        ps.state_path(git_repo).write_text("{}", encoding="utf-8")
    queue = fix_queue.path(git_repo, "audit").read_bytes()
    with pytest.raises(ps.RecordRefused, match=why):
        start_fix(git_repo, finding)
    assert fix_queue.path(git_repo, "audit").read_bytes() == queue
    assert git(git_repo, "branch", "--list") == "* master"


def test_a_fix_never_starts_from_code_that_lacks_the_audited_commit(git_repo):
    """The landing is decided at the first fix run, from what is checked out then.

    Red 2026-12-25: against 19304cd, `DID NOT RAISE RecordRefused`: the fix was cut from master,
    where the audited code does not exist.
    """
    publish(git_repo)
    git(git_repo, "switch", "-qc", "feature")
    edit(git_repo, "# the feature\n")
    git(git_repo, "commit", "-qam", "feature")
    closed_audit(git_repo, ["P2"])
    git(git_repo, "switch", "-q", "master")
    with pytest.raises(ps.RecordRefused, match="does not hold the audited commit"):
        start_fix(git_repo)
    assert entry(git_repo)["status"] == "pending"
    assert git(git_repo, "branch", "--show-current") == "master"
    git(git_repo, "switch", "-q", "feature")
    assert start_fix(git_repo).finding == "F-1"


def test_work_never_lands_on_the_branch_of_an_earlier_fix(git_repo):
    """After its last fix a queue leaves that fix's branch checked out.

    Red 2026-12-25: against 19304cd, `DID NOT RAISE RecordRefused`; the same for the second refusal
    with the `refuse_fix_branch` call removed from `_refuse_other_code`.
    """
    publish(git_repo)
    closed_audit(git_repo, ["P2"])
    start_fix(git_repo)
    commit_fix(git_repo, "F-1")
    with pytest.raises(ps.RecordRefused, match="git switch master"):
        run_start.start("STANDARD", run_id="again", root=git_repo)
    run_start.start("STANDARD", run_id="look", no_fix=True, root=git_repo)
    run_close.abort("only looking", root=git_repo)
    git(git_repo, "switch", "-q", "master")
    closed_audit(git_repo, ["P2"], run_id="again")
    git(git_repo, "switch", "-q", "cca/audit/F-1")
    with pytest.raises(ps.RecordRefused, match="git switch master"):
        run_start.start("", "FIX", parent="again", finding="F-1", run_id="second", root=git_repo)


def test_no_pr_given_when_a_queue_is_continued_keeps_its_fixes_local(git_repo):
    """Red 2026-12-25: against 19304cd, `(False, False) == (True, True)`."""
    publish(git_repo)
    closed_audit(git_repo, ["P2", "P2"])
    fix_queue.update(git_repo, "audit", landing="pr", base=git(git_repo, "rev-parse", "HEAD"),
                     start_branch="master", local_only=False)
    start_fix(git_repo, no_pr=True)
    queue = fix_queue.required(git_repo, "audit")
    assert (queue["no_pr"], queue["local_only"]) == (True, True)


def test_a_finding_id_git_cannot_name_a_branch_by_is_refused(git_repo):
    """Red 2026-12-25: with the name check in `branch_name` disabled, git's own error came back
    instead of this refusal.
    """
    publish(git_repo)
    closed_audit(git_repo)
    for layer in ("L2", "L2.5"):
        file = git_repo / ".claude" / "audits" / "runs" / "audit" / f"{layer}.json"
        file.write_text(file.read_text(encoding="utf-8").replace("F-1", "a..b"), encoding="utf-8")
    fix_queue.create(git_repo, "audit", [{"id": "a..b", "priority": "P2"}], no_pr=False,
                     owner_session=None)
    with pytest.raises(ps.RecordRefused, match=r"'a\.\.b' cannot name a git branch"):
        run_start.start("", "FIX", parent="audit", finding="a..b", root=git_repo)
    assert git(git_repo, "branch", "--list") == "* master"


def test_a_failed_start_puts_the_checkout_back(git_repo, monkeypatch):
    """Red 2026-12-25: with the `landing.leave` call in `open_run` removed, the checkout stayed
    on `cca/audit/F-1`.
    """
    publish(git_repo)
    closed_audit(git_repo)
    monkeypatch.setattr(ps.core, "fingerprint", lambda root: None)
    with pytest.raises(ps.RecordRefused, match="fingerprinted"):
        start_fix(git_repo)
    assert git(git_repo, "branch", "--show-current") == "master"
    assert not ps.state_path(git_repo).exists()
    queue = fix_queue.load(git_repo, "audit")
    assert queue is not None and queue["entries"][0]["status"] == "pending"


def test_a_fix_run_whose_state_was_lost_can_be_started_again(git_repo):
    """Red 2026-12-25: with `fixing` to `fixing` taken out of the queue's moves, the second start
    raised QueueError.
    """
    publish(git_repo)
    closed_audit(git_repo)
    start_fix(git_repo)
    ps.state_path(git_repo).unlink()
    state = run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=git_repo)
    assert state.run_id == "again"


def test_a_fix_run_takes_the_tier_of_its_audit(git_repo):
    """Red 2026-12-25: with the comparison in `tier_of` disabled, `DID NOT RAISE`."""
    closed_audit(git_repo)
    with pytest.raises(ps.RecordRefused, match="takes the tier of its audit run, STANDARD"):
        run_start.start("DEEP", "FIX", parent="audit", finding="F-1", root=git_repo)
    with pytest.raises(ps.RecordRefused, match="--finding"):
        run_start.start("DEEP", "HUNT", finding="F-1", root=git_repo)


def test_a_deferred_run_makes_its_p3_commit_on_a_branch_of_its_own(git_repo):
    """Red 2026-12-25: with `enter_p3_branch` returning at once, the commit was on `master`."""
    base = publish(git_repo)
    deferred_through_l26(git_repo, ["P2", "P3"])
    assert git(git_repo, "branch", "--show-current") == "master"
    plan(git_repo, to_fix=["F-2"], queue=["F-1"])
    fix_and_commit(git_repo, "F-2")
    run_close.close(root=git_repo)
    queue = fix_queue.load(git_repo, "second")
    assert queue is not None
    assert (queue["landing"], queue["base"], queue["start_branch"]) == ("pr", base, "master")
    assert queue["entries"][0]["branch"] == "cca/second/P3"
    assert git(git_repo, "rev-parse", "master") == base


def test_a_deferred_run_does_not_start_over_uncommitted_work(git_repo):
    """Red 2026-12-25: with the check removed from `landing_of_deferred`, `DID NOT RAISE`."""
    through_l26(git_repo, ["P3"], run_id="parent", no_fix=True)
    run_close.close(root=git_repo)
    (git_repo / "app.py").write_text("x = 3\n", encoding="utf-8")
    with pytest.raises(ps.RecordRefused, match=r"uncommitted changes \(app\.py\)"):
        run_start.start("STANDARD", "DEFERRED", parent="parent", root=git_repo)


# --- finishing a fix run ----------------------------------------------------------------------


def edit(repo, text="# half a fix\n") -> None:
    app = pathlib.Path(repo) / "app.py"
    app.write_text(app.read_text(encoding="utf-8") + text, encoding="utf-8")


def record_l4(repo, *findings):
    return run_record.record("L4", fixes=1, output=write_output(
                repo, [{"fix_id": f"FIX-{n}", "finding": f} for n, f in enumerate(findings)]), root=repo)


def entry(repo, finding="F-1", run_id="audit") -> dict:
    return fix_queue.entry_of(fix_queue.required(repo, run_id), finding)


def park(repo, finding="F-1") -> None:
    """The open fix run of `finding`, parked at the cap, reverted and closed."""
    state = ps.load(repo)
    assert state is not None
    edit(repo)
    record_l4(repo, finding)
    append_ledger(repo, state.run_id, 0, outcome_rows=1, outcome_result="parked",
                  attempts=PARKED_ATTEMPTS)
    fix_runs.end("parked", "3 cycles", root=repo)
    git(repo, "checkout", "--", "app.py")
    run_close.close(root=repo)


def test_l4_may_not_answer_another_finding(git_repo):
    """Red 2026-12-25: with the check in `_check_shape` disabled, `DID NOT RAISE`."""
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L4 answers F-2, but this run fixes F-1 only"):
        record_l4(git_repo, "F-1", "F-2")
    record_l4(git_repo, "F-1", "F-1")


@pytest.mark.parametrize("given, why", [
    ([], "needs --test-cmd"),
    (["pytest -q && rm x"], "uses &&"),
    (["pytest -q | tee log"], r"uses \|"),
    (["  "], "no program"),
    (["PYTHONPATH=. pytest -q"], "uses PYTHONPATH=.;"),
    (["pytest 'x"], "cannot be split"),
])
def test_l5_of_a_fix_run_needs_a_command_it_can_run_again(given, why):
    """Red 2026-12-25: with `test_commands` accepting shell operators, `DID NOT RAISE`."""
    with pytest.raises(ps.RecordRefused, match=why):
        fix_runs.test_commands(given)


def test_l5_keeps_the_commands_it_ran(git_repo):
    """Red 2026-12-25: with the backslash left as shlex's escape character, the Windows path lost
    its separator.
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    edit(git_repo)
    record_l4(git_repo, "F-1")
    with pytest.raises(ps.RecordRefused, match="needs --test-cmd"):
        run_record.record("L5", root=git_repo)
    state = run_record.record("L5", test_cmds=["python -m pytest 'tests/a b.py'", r"pytest tests\test_a.py"],
                              root=git_repo)
    assert state.layers["L5"]["test_cmds"] == [["python", "-m", "pytest", "tests/a b.py"],
                                               ["pytest", r"tests\test_a.py"]]


@pytest.mark.parametrize("commits", [0, 2])
def test_close_needs_exactly_one_commit(git_repo, commits):
    """Red 2026-12-25: with `close_reasons` accepting any number of commits, the refusal no
    longer named the count.
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    fix_and_commit(git_repo, "F-1")
    if commits == 0:
        git(git_repo, "reset", "-q", "--soft", "HEAD~1")
    else:
        git(git_repo, "commit", "-q", "--allow-empty", "-m", "and another")
    with pytest.raises(ps.RecordRefused, match=f"it made {commits} commits since .* must make 1"):
        run_close.close(root=git_repo)
    assert entry(git_repo)["status"] == "fixing"


def test_close_refuses_a_commit_made_on_another_branch(git_repo):
    """The queue publishes the branch it recorded, which would lack the fix.

    Red 2026-12-25 against 11bac49: DID NOT RAISE RecordRefused.
    """
    publish(git_repo)
    closed_audit(git_repo)
    start_fix(git_repo)
    git(git_repo, "switch", "-qc", "elsewhere")
    fix_and_commit(git_repo, "F-1")
    with pytest.raises(ps.RecordRefused, match="elsewhere is checked out, not cca/audit/F-1"):
        run_close.close(root=git_repo)
    assert entry(git_repo)["status"] == "fixing"


def test_close_refuses_a_commit_that_rewrote_the_one_before(git_repo):
    """An amended commit counts as one, and drops the commit the fix started from.

    Red 2026-12-25 against 11bac49: DID NOT RAISE RecordRefused.
    """
    closed_audit(git_repo)
    git(git_repo, "commit", "-q", "--allow-empty", "-m", "the user's last commit")
    start_fix(git_repo)
    fix_and_commit(git_repo, "F-1")
    git(git_repo, "reset", "-q", "--soft", "HEAD~1")
    git(git_repo, "commit", "-q", "--amend", "-m", "both")
    with pytest.raises(ps.RecordRefused, match="no longer holds .* it started from"):
        run_close.close(root=git_repo)
    assert entry(git_repo)["status"] == "fixing"


def test_a_fix_run_closes_on_its_one_commit(git_repo):
    """Red 2026-12-25: with `settle` storing the base commit, the entry named the wrong commit."""
    closed_audit(git_repo)
    start_fix(git_repo)
    sha = commit_fix(git_repo, "F-1")
    assert (entry(git_repo)["status"], entry(git_repo)["commit"]) == ("committed", sha)
    assert not ps.state_path(git_repo).exists()


def test_a_pr_fix_does_not_start_from_the_fix_before_it(git_repo):
    """Red 2026-12-25: with `_enter` branching from HEAD, the second fix started from the first
    one's commit.
    """
    base = publish(git_repo)
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    first = commit_fix(git_repo, "F-1")
    state = start_fix(git_repo, "F-2")
    assert state.start_commit == base
    assert git(git_repo, "branch", "--show-current") == "cca/audit/F-2"
    assert git(git_repo, "rev-parse", "cca/audit/F-1") == first


def test_fixes_of_a_branchs_own_changes_are_commits_on_it(git_repo):
    """Red 2026-12-25: with the branch check in `_enter` disabled, `DID NOT RAISE` from `master`.
    """
    publish(git_repo)
    git(git_repo, "switch", "-qc", "feature")
    edit(git_repo, "# the feature\n")
    git(git_repo, "commit", "-qam", "feature")
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    first = commit_fix(git_repo, "F-1")
    git(git_repo, "switch", "-q", "master")
    with pytest.raises(ps.RecordRefused, match="commits on feature, which is not checked out"):
        start_fix(git_repo, "F-2")
    git(git_repo, "switch", "-q", "feature")
    assert start_fix(git_repo, "F-2").start_commit == first
    assert git(git_repo, "branch", "--show-current") == "feature"


def test_an_ended_run_closes_once_the_fix_is_reverted(git_repo):
    """Red 2026-12-25: with the `ended` reason removed from `commit_reasons`, a commit was
    allowed after the revert.
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    edit(git_repo)
    record_l4(git_repo, "F-1")
    state = fix_runs.end("blocked", "the architect said BLOCKED", root=git_repo)
    with pytest.raises(ps.RecordRefused, match=r"revert what is left.*app\.py"):
        run_close.close(root=git_repo)
    with pytest.raises(ps.RecordRefused, match="ended without a fix"):
        run_record.record("L5", test_cmds=["pytest"], root=git_repo)
    git(git_repo, "checkout", "--", "app.py")
    decision = ps.verify_commit_allowed(state, git_repo)
    assert not decision.allowed and "nothing to commit" in decision.reasons[0]
    run_close.close(root=git_repo)
    assert (entry(git_repo)["status"], entry(git_repo)["reason"]) == (
        "blocked", "the architect said BLOCKED")


def test_parking_needs_the_attempts(git_repo):
    """Red 2026-12-25: with the `parked` branch of `end` disabled, `DID NOT RAISE`."""
    closed_audit(git_repo)
    start_fix(git_repo)
    edit(git_repo)
    record_l4(git_repo, "F-1")
    with pytest.raises(ps.RecordRefused, match="no parked outcome row"):
        fix_runs.end("parked", "3 cycles", root=git_repo)
    git(git_repo, "checkout", "--", "app.py")
    park(git_repo)
    assert (entry(git_repo)["status"], entry(git_repo)["attempts"]) == ("parked", PARKED_ATTEMPTS)


def test_only_a_new_verdict_drops_a_finding(git_repo):
    """Red 2026-12-25: with the verdict check in `end` disabled, `DID NOT RAISE`."""
    closed_audit(git_repo)
    (git_repo / "app.py").write_text("x = 9\n", encoding="utf-8")
    git(git_repo, "commit", "-qam", "someone else's change")
    start_fix(git_repo)
    with pytest.raises(ps.RecordRefused, match="dropped only when L2.5"):
        fix_runs.end("dropped", "gone", root=git_repo)
    append_ledger(git_repo, "fix-F-1", 1, verdict="STALE")
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0,
                                      "stale": 1}, output=verdicts_output(git_repo, stale=1),
                      root=git_repo)
    fix_runs.end("dropped", "the line is gone", root=git_repo)
    run_close.close(root=git_repo)
    assert entry(git_repo)["status"] == "dropped"


def test_aborting_a_fix_run_skips_its_finding(git_repo):
    """Red 2026-12-25: with the queue update removed from `abort`, the finding stayed `fixing`."""
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    run_close.abort("the tests need a database", root=git_repo)
    assert (entry(git_repo)["status"], entry(git_repo)["reason"]) == (
        "skipped", "the tests need a database")
    following = fix_queue.next_pending(fix_queue.required(git_repo, "audit"))
    assert following is not None and following["id"] == "F-2"


def test_a_damaged_queue_does_not_stop_an_abort(git_repo, capsys):
    """Red 2026-12-25: with `skip_aborted` not catching QueueError, the abort itself raised it."""
    closed_audit(git_repo)
    start_fix(git_repo)
    fix_queue.path(git_repo, "audit").write_text("{", encoding="utf-8")
    log = run_close.abort("give up", root=git_repo)
    assert log is not None and "fix queue not updated" in log.read_text(encoding="utf-8")
    assert "warning: the fix queue was not updated" in capsys.readouterr().err


def test_a_parked_finding_stays_in_the_queue_and_gets_one_more_cycle(git_repo):
    """Red 2026-12-25: with `caps` ignoring the queue entry, the retry had the full cap; with a
    FIX run's parked finding pooled by `_write_summary`, the pool held F-1.
    """
    closed_audit(git_repo)
    start_fix(git_repo)
    assert caps(git_repo, "fix-F-1") == {}
    park(git_repo)
    summary = json.loads((git_repo / ".claude" / "audits" / "runs" / "fix-F-1" / "summary.json")
                         .read_text(encoding="utf-8"))
    assert summary["pool"] == [] and summary["prior_attempts"] == {}
    fix_queue.move(git_repo, "audit", "F-1", "pending")
    run_start.start("", "FIX", parent="audit", finding="F-1", run_id="retry", root=git_repo)
    assert caps(git_repo, "retry") == {"F-1": 1}


@pytest.mark.parametrize("priority, owed", [("P1", 1), ("P2", 0)])
def test_a_carried_finding_is_looked_up_in_the_audits_ledger_rows(git_repo, monkeypatch, priority,
                                                                  owed):
    """Red 2026-12-25: with `_planned_p1` reading the fix run's own rows it raised ValueError (0
    CONFIRMED rows); without its filter by finding, the P2 case counted the P1 beside it.
    """
    closed_audit(git_repo, [priority, "P1"], queue=["F-1", "F-2"])
    with (git_repo / ps.LEDGER).open("a", encoding="utf-8") as ledger:
        for finding, given in (("F-1", priority), ("F-2", "P1")):
            ledger.write(json.dumps({"run_id": "audit", "finding_id": finding,
                                     "priority": given, "verdict": "CONFIRMED"}) + "\n")
    if priority == "P2":
        start_fix(git_repo, "F-2")
        run_close.abort("not this one", root=git_repo)
    start_fix(git_repo)
    monkeypatch.chdir(git_repo)
    assert tc._planned_p1() == owed


def test_a_queued_p1_owes_the_deferred_batch_no_proof(git_repo, monkeypatch):
    """Red 2026-12-25: with `_planned_p1` as of 9e48b8b, `assert 1 == 0`."""
    deferred_through_l26(git_repo, ["P1", "P3"])
    with (git_repo / ps.LEDGER).open("a", encoding="utf-8") as ledger:
        for finding, priority in (("F-1", "P1"), ("F-2", "P3")):
            ledger.write(json.dumps({"run_id": "second", "finding_id": finding,
                                     "priority": priority, "verdict": "CONFIRMED"}) + "\n")
    plan(git_repo, to_fix=["F-2"], queue=["F-1"])
    monkeypatch.chdir(git_repo)
    assert tc._planned_p1() == 0


def test_no_deferred_pass_is_offered_while_a_queue_is_unfinished(git_repo):
    """Red 2026-12-25: with the queue check removed from `deferred_report`, the pass was offered.
    """
    closed_audit(git_repo, ["P2", "P3"], queue=["F-1"], deferred=["F-2"])
    offer = deferred_offer.deferred_report(root=git_repo)
    assert offer.run_id == "audit" and offer.offered is False
    assert "/audit-fix continue" in offer.reasons[0]


def test_the_newest_run_offered_is_never_a_fix_run(git_repo):
    """Red 2026-12-25: with FIX summaries left in `_deferred_context`, the report was about the
    fix run.
    """
    closed_audit(git_repo, ["P2", "P3"], queue=["F-1"], deferred=["F-2"])
    start_fix(git_repo)
    commit_fix(git_repo, "F-1")
    offer = deferred_offer.deferred_report(root=git_repo)
    assert offer.run_id == "audit" and offer.offered is True
    assert "fix run defers nothing" in deferred_offer.deferred_report("fix-F-1", root=git_repo).reasons[0]
