"""The Stop hook between two fix runs, where no run is open and the rest of a queue could be dropped."""

from __future__ import annotations

import io
import json

import pytest
from conftest import _git, load_hook, make_repo

from cca_checks import fix_queue, queue_steps, run_close, run_pause, run_start
from cca_checks import pipeline_state as ps

stop = load_hook("cca_stop_guard.py")
guard = load_hook("cca_pipeline_guard.py")


def _stop(monkeypatch, capsys, repo, **payload) -> str | None:
    """The reason the turn may not end; None when it may."""
    body = {"hook_event_name": "Stop", "cwd": str(repo), "session_id": "mine", **payload}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(body)))
    assert stop.main() == 0
    out = capsys.readouterr().out.strip()
    return json.loads(out)["reason"] if out else None


def _queue(repo, *statuses, owner="mine") -> dict:
    queue = fix_queue.create(
        repo, "audit", [{"id": f"F-{n}", "priority": "P2"} for n, _ in enumerate(statuses, 1)],
        no_pr=False, owner_session=owner)
    for entry, status in zip(queue["entries"], statuses, strict=True):
        entry["status"] = status
    fix_queue.save(repo, queue)
    return queue


def _loaded(repo) -> dict:
    return fix_queue.required(repo, "audit")


def test_a_pending_queue_holds_its_session_three_times(monkeypatch, capsys, git_repo):
    """Red 2026-12-25: with the refusal not counted in `_judge_queue`, all five stops were
    blocked.
    """
    _queue(git_repo, "pr_open", "pending", "pending")
    reasons = [_stop(monkeypatch, capsys, git_repo) for _ in range(5)]
    assert [r is not None for r in reasons] == [True, True, True, False, False]
    first = reasons[0]
    assert first is not None and "F-2, F-3 still to fix" in first and "pipeline queue" in first
    log = (git_repo / ".claude" / "audits" / "EXECUTION_LOG.md").read_text(encoding="utf-8")
    assert log.count("STOPPED_INCOMPLETE") == 1 and "F-2, F-3 not fixed" in log


@pytest.mark.parametrize("why", ["paused", "stopped", "waiting", "truncated", "theirs"])
def test_a_queue_that_asks_for_nothing_does_not_hold(monkeypatch, capsys, git_repo, why):
    """Red 2026-12-25: with, in turn, the paused, the stopped, the status and the owner condition
    dropped, the matching case was blocked. The truncated file is a control.
    """
    _queue(git_repo, "waiting" if why == "waiting" else "pending", "pr_open",
           owner="another" if why == "theirs" else "mine")
    if why == "paused":
        queue_steps.pause(git_repo, "lunch")
    elif why == "stopped":
        queue_steps.stop(git_repo, "enough")
    elif why == "truncated":
        fix_queue.path(git_repo, "audit").write_text("{", encoding="utf-8")
    assert _stop(monkeypatch, capsys, git_repo) is None


def test_an_open_run_is_judged_before_the_queue(monkeypatch, capsys, git_repo):
    """Red 2026-12-25: with the open run check removed from `find_queue_root`, the stop was
    blocked.
    """
    run_start.start("FAST", root=git_repo)
    run_pause.pause("the session ends here", root=git_repo)
    _queue(git_repo, "pending")
    assert _stop(monkeypatch, capsys, git_repo) is None
    assert _loaded(git_repo)["stop_refusals"] == 0


@pytest.mark.parametrize("owner, session, held", [
    ("mine", "mine", True), ("another", "mine", False), (None, "mine", False), (None, None, False)])
def test_a_queue_below_the_session_holds_only_its_owner(monkeypatch, capsys, tmp_path, owner,
                                                        session, held):
    """Red 2026-12-25: with a queue of no known owner held below, and with the registered queues
    not looked at, the matching case failed.
    """
    main = make_repo(tmp_path, ".claude/\n")
    child = main / ".claude" / "worktrees" / "x"
    child.mkdir(parents=True)
    make_repo(child, ".claude/\n")
    _queue(child, "pending", owner=owner)
    ps.core.register(child, "audit")
    assert (_stop(monkeypatch, capsys, main, session_id=session) is not None) is held
    assert _loaded(child)["stop_refusals"] == int(held)


def test_a_checkout_stays_registered_until_its_queue_is_done(git_repo):
    """Red 2026-12-25: with `forget_if_done` always unregistering, no queue root was left."""
    run_start.start("FAST", root=git_repo)
    _queue(git_repo, "pending", "pending")
    run_close.abort("only to end the run", root=git_repo)
    assert [str(r) for r in ps.core.registered_queue_roots()] == [str(git_repo.resolve())]
    assert ps.core.registered_roots() == []
    queue_steps.skip(git_repo, "F-1", "later")
    assert ps.core.registered_queue_roots() != []
    queue_steps.skip(git_repo, "F-2", "later")
    assert ps.core._read_registry(ps.core.registry_path()) == {}


def test_an_open_queue_blocks_no_commit(monkeypatch, git_repo):
    """Control: the commit guard reads open runs only, and no line of it changed, so there is no
    red run to show. It pins that a registered queue is not taken for a run.
    """
    _queue(git_repo, "pending")
    ps.core.register(git_repo, "audit")
    (git_repo / "app.py").write_text("x = 5\n", encoding="utf-8")
    _git(git_repo, "add", "app.py")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"tool_name": "Bash", "cwd": str(git_repo),
         "tool_input": {"command": "git commit -m x"}})))
    assert guard.main([]) == 0
