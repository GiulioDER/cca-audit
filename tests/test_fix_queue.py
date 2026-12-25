"""The per-bug fix queue: its order, the moves it allows, and how a damaged file is refused."""

from __future__ import annotations

import pytest

from cca_checks import fix_queue


def _finding(fid, priority="P2", **over):
    return {"id": fid, "priority": priority, "file": "app.py", "line": 1, "claim": "c", **over}


def _queue(root, *findings, run_id="audit"):
    return fix_queue.create(root, run_id, list(findings) or [_finding("A")], no_pr=False,
                            owner_session=None)


def _to(root, *statuses, finding="A"):
    for status in statuses:
        fix_queue.move(root, "audit", finding, status)


def test_p1_come_first_then_the_given_order(tmp_path):
    """Red proof: `create` sorting on a constant kept the given order, `['A', 'B', 'C']`."""
    queue = _queue(tmp_path, _finding("A"), _finding("B", "P1"), _finding("C"))
    assert [e["id"] for e in queue["entries"]] == ["B", "A", "C"]
    assert {e["status"] for e in queue["entries"]} == {"pending"}
    assert fix_queue.load(tmp_path, "audit") == queue


@pytest.mark.parametrize("before, after", [
    ((), "pr_open"),
    (("fixing", "dropped"), "pending"),
    (("fixing", "blocked"), "pending"),
])
def test_a_move_the_table_does_not_allow_is_refused(tmp_path, before, after):
    """Red proof: with `move` checking only that the status is a known one, `DID NOT RAISE
    QueueError`.
    """
    _queue(tmp_path)
    _to(tmp_path, *before)
    stored = fix_queue.path(tmp_path, "audit").read_bytes()
    with pytest.raises(fix_queue.QueueError, match="cannot go from"):
        fix_queue.move(tmp_path, "audit", "A", after)
    assert fix_queue.path(tmp_path, "audit").read_bytes() == stored


def test_a_parked_finding_is_retried_once(tmp_path):
    """Red proof: without the line in `move` that sets `retried`, the assertion on it read False.
    """
    attempts = [{"gate": "L5", "reject_reason": "red"}]
    _queue(tmp_path)
    _to(tmp_path, "fixing")
    fix_queue.move(tmp_path, "audit", "A", "parked", attempts=attempts)
    entry = fix_queue.move(tmp_path, "audit", "A", "pending")
    assert entry["retried"] is True and entry["attempts"] == attempts
    _to(tmp_path, "fixing", "parked")
    with pytest.raises(fix_queue.QueueError, match="already retried"):
        fix_queue.move(tmp_path, "audit", "A", "pending")


def test_a_finding_parked_before_it_was_queued_gets_no_second_retry(tmp_path):
    """Red proof: with `_entry` writing `retried` False whatever the attempts, `DID NOT RAISE
    QueueError`.
    """
    attempts = [{"gate": "L5", "reject_reason": "red"}]
    queue = _queue(tmp_path, _finding("A", prior_attempts=attempts))
    assert queue["entries"][0]["attempts"] == attempts
    _to(tmp_path, "fixing", "parked")
    with pytest.raises(fix_queue.QueueError, match="already retried"):
        fix_queue.move(tmp_path, "audit", "A", "pending")


def test_the_finding_being_fixed_is_next_then_the_first_pending_one(tmp_path):
    """Red proof: `next_pending` looking for `pending` before `fixing` returned `A`."""
    _queue(tmp_path, _finding("A"), _finding("B"))
    _to(tmp_path, "fixing", finding="B")
    assert fix_queue.next_pending(fix_queue.load(tmp_path, "audit"))["id"] == "B"
    _to(tmp_path, "committed", finding="B")
    assert fix_queue.next_pending(fix_queue.load(tmp_path, "audit"))["id"] == "A"


@pytest.mark.parametrize("text", [
    '{"schema": 1',
    '{"schema": 1, "run_id": "other", "entries": []}',
    '{"schema": 1, "run_id": "audit", "entries": [{"id": "A", "status": "done"}]}',
])
def test_a_damaged_queue_file_is_refused_by_name(tmp_path, text):
    """Red proof: with `load` ignoring what `_why_malformed` says, the file of another run was
    accepted, `DID NOT RAISE QueueError`.
    """
    _queue(tmp_path)
    fix_queue.path(tmp_path, "audit").write_text(text, encoding="utf-8")
    with pytest.raises(fix_queue.QueueError, match=r"runs/audit/queue\.json"):
        fix_queue.load(tmp_path, "audit")
    with pytest.raises(fix_queue.QueueError, match=r"runs/audit/queue\.json"):
        fix_queue.unfinished(tmp_path)


def test_a_stopped_queue_is_not_unfinished(tmp_path):
    """Red proof: `unfinished` without its `stopped` condition returned the queue instead of
    None.
    """
    _queue(tmp_path)
    assert fix_queue.unfinished(tmp_path)["run_id"] == "audit"
    queue = fix_queue.stop(tmp_path, "audit", "enough for today")
    assert fix_queue.unfinished(tmp_path) is None
    assert queue["stopped"]["reason"] == "enough for today"
    assert queue["entries"][0]["status"] == "pending"


def test_a_queue_that_only_waits_is_not_unfinished(tmp_path):
    """Red proof: `unfinished` without its `next_pending` condition returned the queue instead of
    None.
    """
    _queue(tmp_path)
    _to(tmp_path, "fixing", "committed", "waiting")
    assert fix_queue.unfinished(tmp_path) is None


def test_a_paused_queue_stays_unfinished_and_resumes(tmp_path):
    """Red proof: with `unpause` leaving `paused` alone, the last assertion found the pause still
    there.
    """
    _queue(tmp_path)
    assert fix_queue.pause(tmp_path, "audit", "lunch")["paused"]["reason"] == "lunch"
    assert fix_queue.unfinished(tmp_path)["run_id"] == "audit"
    assert fix_queue.unpause(tmp_path, "audit")["paused"] is None


def test_a_deferred_runs_p3_commit_is_an_entry_that_is_already_committed(tmp_path):
    """Red proof: without the status `create` gives the batch entry, `P3` was `pending`."""
    queue = fix_queue.create(
        tmp_path, "audit", [_finding("A")], no_pr=True, owner_session="s",
        batch={"fix_run": "audit", "commit": "c" * 40, "branch": "cca/audit/P3"})
    assert [(e["id"], e["status"]) for e in queue["entries"]] == [("P3", "committed"),
                                                                  ("A", "pending")]
    assert queue["entries"][0]["commit"] == "c" * 40
    assert queue["no_pr"] is True and queue["owner_session"] == "s"
