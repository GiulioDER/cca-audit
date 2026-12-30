"""The fix queue of an audit run: which confirmed findings are fixed next, and where each stands.

`pipeline close` writes `runs/<run_id>/queue.json` for a run that queued its P1 and P2 findings;
each finding is then fixed in its own run (`--mode FIX`), landed, and followed here until its
pull request is open. Pure rules over that one file: no git, no GitHub and no run state, so they
test without a repository (`landing.py` asks git and GitHub, `pipeline_state.py` owns the runs).
"""

from __future__ import annotations

import json
import os
import pathlib
from datetime import datetime, timezone

SCHEMA = 1
NAME = "queue.json"
STATUSES = ("pending", "fixing", "committed", "pr_open", "waiting", "parked", "blocked",
            "skipped", "dropped")
_MOVES = {
    "pending": ("fixing", "skipped"),
    # To itself: a fix run whose state file was lost is started again.
    "fixing": ("fixing", "committed", "parked", "blocked", "dropped", "skipped"),
    "committed": ("pr_open", "waiting", "pending", "blocked"),
    "waiting": ("waiting", "pr_open", "pending", "blocked", "skipped"),
    "skipped": ("pending",),
    "parked": ("pending",),
}
_ORDER = {"P1": 0, "P2": 1}
_NAME = str | None
_QUEUE_FIELDS = {
    "schema": int, "run_id": str, "audited": _NAME, "landing": _NAME, "base": _NAME,
    "start_branch": _NAME, "local_only": bool | None, "no_pr": bool, "owner_session": _NAME,
    "stop_refusals": int, "stop_logged": bool, "paused": dict | None, "stopped": dict | None,
    "entries": list,
}
_ENTRY_FIELDS = {
    "id": str, "priority": str, "status": str, "fix_run": _NAME, "branch": _NAME, "base": _NAME,
    "commit": _NAME, "pr": int | None, "waits_for": list, "reason": str, "attempts": list,
    "retried": bool, "rebuilt": bool, "test_cmds": list, "verdict": str,
}


class QueueError(ValueError):
    """A queue file that cannot be read, or a change its rules do not allow."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _runs(root) -> pathlib.Path:
    return pathlib.Path(root) / ".claude" / "audits" / "runs"


def path(root, run_id: str) -> pathlib.Path:
    return _runs(root) / run_id / NAME


def _entry(finding: dict) -> dict:
    """One queued finding. One that arrives with `prior_attempts` was parked before, so its
    one retry is this queue's first try. One an earlier run declared parked at L4 made no attempt:
    it brings only the `parked_reason`."""
    attempts = finding.get("prior_attempts") or []
    return {
        "id": finding["id"], "priority": finding["priority"], "status": "pending",
        "fix_run": None, "branch": None, "base": None, "commit": None, "pr": None,
        "waits_for": [], "reason": "", "attempts": attempts, "retried": bool(attempts),
        "rebuilt": False, "test_cmds": [], "verdict": "",
        **({"parked_reason": finding["parked_reason"]} if finding.get("parked_reason") else {}),
    }


def create(root, run_id: str, findings: list[dict], *, no_pr: bool, owner_session: str | None,
           audited: str | None = None, batch: dict | None = None,
           landing: dict | None = None) -> dict:
    """Write the queue of `run_id`: P1 first, then the given order.

    `batch` is the one commit a deferred run made of its P3 fixes, which lands like a finding:
    its `fix_run`, `commit`, `branch` and `test_cmds`, stored as the entry `P3`; `landing` is
    where that run decided its fixes land. Any other queue decides at its first fix run, from a
    checkout that must hold `audited`, the commit the run read.
    """
    where = landing or {}
    entries = [_entry(f) for f in sorted(findings, key=lambda f: _ORDER.get(f["priority"], 2))]
    if batch is not None:
        entries.insert(0, {**_entry({"id": "P3", "priority": "P3"}), "status": "committed",
                           **batch})
    queue = {
        "schema": SCHEMA, "run_id": run_id, "audited": audited, "landing": where.get("kind"),
        "base": where.get("base"), "start_branch": where.get("start_branch"),
        "local_only": where.get("local_only"), "no_pr": no_pr, "owner_session": owner_session,
        "stop_refusals": 0, "stop_logged": False, "paused": None, "stopped": None,
        "entries": entries,
    }
    save(root, queue)
    return queue


def save(root, queue: dict) -> None:
    dest = path(root, queue["run_id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps(queue, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, dest)


def _wrong_fields(found: dict, fields: dict) -> list[str]:
    return [name for name, kind in fields.items()
            if name not in found or not isinstance(found[name], kind)]


def _why_malformed(queue, run_id: str) -> str | None:
    if not isinstance(queue, dict) or queue.get("schema") != SCHEMA:
        return f"it is not a schema {SCHEMA} queue"
    if queue.get("run_id") != run_id:
        return f"it names run {queue.get('run_id')!r}"
    entries = queue.get("entries")
    if not isinstance(entries, list) or not all(
            isinstance(e, dict) and isinstance(e.get("id"), str) and e.get("status") in STATUSES
            for e in entries):
        return "its entries are not findings with a known status"
    wrong = _wrong_fields(queue, _QUEUE_FIELDS) + [
        f"{field} of {e['id']}" for e in entries for field in _wrong_fields(e, _ENTRY_FIELDS)]
    return f"missing or of the wrong kind: {', '.join(wrong)}" if wrong else None


def load(root, run_id: str) -> dict | None:
    """The queue of `run_id`; None when that run has none."""
    file = path(root, run_id)
    if not file.is_file():
        return None
    try:
        queue = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise QueueError(f"the fix queue {file.as_posix()} cannot be read "
                         f"({exc.__class__.__name__}: {exc}); restore or move it") from exc
    why = _why_malformed(queue, run_id)
    if why:
        raise QueueError(f"the fix queue {file.as_posix()} cannot be used: {why}; restore or "
                         "move it")
    return queue


def all_queues(root) -> list[dict]:
    """Every queue in this checkout, by run id, which starts with its date unless one was given."""
    base = _runs(root)
    found = [load(root, p.parent.name) for p in sorted(base.glob(f"*/{NAME}"))] \
        if base.is_dir() else []
    return [q for q in found if q is not None]


def next_pending(queue: dict) -> dict | None:
    """The finding being fixed, else the first one still to fix."""
    for status in ("fixing", "pending"):
        for entry in queue["entries"]:
            if entry["status"] == status:
                return entry
    return None


def unfinished(root) -> dict | None:
    """The queue that still has a finding to fix and was not stopped, if any."""
    return next((q for q in all_queues(root) if not q["stopped"] and next_pending(q)), None)


def entry_of(queue: dict, finding: str) -> dict:
    for entry in queue["entries"]:
        if entry["id"] == finding:
            return entry
    raise QueueError(f"run {queue['run_id']} queued no finding {finding!r}")


def required(root, run_id: str) -> dict:
    queue = load(root, run_id)
    if queue is None:
        raise QueueError(f"run {run_id!r} has no fix queue")
    return queue


def move(root, run_id: str, finding: str, status: str, **fields) -> dict:
    """Give `finding` a new status and any other entry `fields`; returns its entry."""
    queue = required(root, run_id)
    entry = entry_of(queue, finding)
    before = entry["status"]
    if status not in _MOVES.get(before, ()):
        raise QueueError(f"finding {finding} cannot go from {before} to {status}")
    if before == "parked":
        if entry["retried"]:
            raise QueueError(f"finding {finding} was already retried after it was parked; it "
                             "waits for a human")
        entry["retried"] = True
    entry.update(fields, status=status)
    save(root, queue)
    return entry


def update(root, run_id: str, **fields) -> dict:
    """Set queue level `fields`; returns the queue."""
    queue = required(root, run_id)
    queue.update(fields)
    save(root, queue)
    return queue


def keep_local(root, run_id: str) -> dict:
    """Publish nothing more for this queue, from now on."""
    return update(root, run_id, no_pr=True, local_only=True)


def stop(root, run_id: str, reason: str) -> dict:
    """End the queue where it stands: nothing in it is fixed next, and nothing is lost."""
    return update(root, run_id, stopped={"at": _now(), "reason": reason})


def pause(root, run_id: str, reason: str) -> dict:
    return update(root, run_id, paused={"at": _now(), "reason": reason})


def unpause(root, run_id: str) -> dict:
    """Carry on with a paused or stopped queue, its Stop hook refusals given back."""
    return update(root, run_id, paused=None, stopped=None, stop_refusals=0, stop_logged=False)
