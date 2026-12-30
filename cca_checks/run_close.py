"""Retiring a run: `close` when it owes nothing, `abort` when it is given up.

`close` writes what outlives the run: its fix queue, its summary and its copy for the bug ledger.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

from . import (
    deferred,
    false_positives,
    fix_queue,
    fix_runs,
    layer_outputs,
    plan_answer,
    run_brief,
)
from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core


def _capture_pending(state: PipelineState, root) -> None:
    gate = state.layers.get("L6")
    capture_run(root, state.run_id,
                str(gate.get("detail", "")) if isinstance(gate, dict) else "")


def capture_run(root, run_id: str, verdict: str) -> None:
    """Save a closed run for the bug ledger; a failure is a warning, never a refusal.

    The ledger records a run only after its pull request merges (`bugs resolve`), and by
    then the worktree may be gone, so the run's files are copied out now.
    """
    try:
        from .bugs import pending
        pending.capture(root, run_id, verdict)
    except Exception as exc:  # noqa: BLE001 (see the docstring)
        print(f"warning: could not save this run for the bug ledger "
              f"({exc.__class__.__name__}: {exc})", file=sys.stderr)


def abort(reason: str, root: str | pathlib.Path = ".") -> pathlib.Path | None:
    """Close an open run WITHOUT satisfying its gates, leaving a trail."""
    path = ps.state_path(root)
    if not path.exists():
        return None
    state = None
    try:
        state = ps.load(root)
        run_id = state.run_id if state else "unknown"
    except ValueError:
        run_id = "unparseable"
    # Only a fix audit run pins trees (refs/cca/<run_id>/), and an unreadable state names none.
    left = ps._unpin(run_id, root) if state is not None and state.fix_audit else ""
    if state is not None and state.mode == "FIX":
        left += fix_runs.skip_aborted(state, reason, root)
    log = core.append_log(root, f"| {core.now()} | run {run_id} | ABORTED | {reason}{left} |")
    path.unlink()
    ps.forget_if_done(root)
    return log


def _pooled_verdicts(state: PipelineState, root) -> list[dict]:
    """The L2.5 rows the pool is taken from; refuses when they are owed and the file is lost.

    The recorded counts say whether L2.5 left a finding to a later pass. When it left none, as in
    a fix or a deferred run, a lost file takes nothing from the pool and the run may close.
    """
    left = ps._layer_count(state, "L2.5", "unverified") or 0
    if state.no_fix:
        left += ps._layer_count(state, "L2.5", "confirmed") or 0
    if not left:
        return []
    verdicts = false_positives.stored_verdicts(
        state, root, "this run cannot be closed",
        "keep its fixes, have them committed if they are not, and audit the same code again, for "
        "example with `/audit-fix commit <N>` (`/cca-lite commit <N>` in OpenCode), where the last "
        "N commits hold it. That audit starts afresh, so it may not report the same findings")
    return [{"id": i, "verdict": verdict} for i, verdict in verdicts.items()]


def _unfixed(state: PipelineState, root) -> dict[str, str]:
    """The planned findings this run did not fix, each with its reason; refuses when a lost file
    hides which they are."""
    try:
        return plan_answer.unfixed(state, root)
    except layer_outputs.ShapeError as exc:
        raise RecordRefused(
            f"this run cannot be closed: {exc}, so which planned findings were fixed is unknown. "
            "Record that layer again with the same file, then each later layer this run owes, and "
            "close; if one of those records is refused, keep the fixes and end the run with "
            '`python -m cca_checks pipeline abort --reason "<why>"`') from exc


def _write_summary(state: PipelineState, root) -> None:
    """Write runs/<run_id>/summary.json: what a later deferred pass reads about this run.

    `base_tree` is the start fingerprint, the tree this run's auditors read. A deferred pass
    judges STALE against it: `commit` already holds this run's own fixes, so a finding those
    fixes removed would read there as never present. Readers use `.get`, so the key is an
    addition within schema 1.

    A finding parked at the repair cap joins the pool of a first run, with the attempts its fix
    made as `prior_attempts`, and no longer waits on a human. A deferred run is never offered
    another pass, so what it parks still does. A fix run's stays in its queue. A finding L4
    declares parked goes the same two ways, with its reason in `declared_parked`.
    """
    unfixed = _unfixed(state, root)
    pool = deferred.pool_ids(_pooled_verdicts(state, root),
                             ps._stored_json(state, "L3", root), no_fix=state.no_fix)
    parked: dict[str, list[dict]] = {}
    if state.mode not in ("DEFERRED", "FIX"):
        l4 = ps._stored_json(state, "L4", root)
        try:
            pool, parked = deferred.with_parked(
                root, state.run_id, pool, layer_outputs.l4_fixes(l4) if l4 is not None else [])
        except ValueError as exc:
            raise RecordRefused(str(exc)) from exc
        pool = list(dict.fromkeys([*pool, *unfixed]))
    summary = {
        "schema": deferred.SUMMARY_SCHEMA, "run_id": state.run_id, "tier": state.tier,
        "mode": state.mode, "no_fix": state.no_fix, "base_commit": state.base_commit,
        "base_tree": state.base_tree,
        "commit": ps._commit_of(root, "HEAD"), "parent": state.parent,
        "started_utc": state.started_utc, "completed_utc": core.now(),
        "pool": pool,
        "prior_attempts": parked,
        "declared_parked": unfixed,
        "human_pending": (ps._layer_count(state, "L2.5", "uncertain") or 0)
        + (deferred.parked_count(root, state.run_id) + len(unfixed)
           if state.mode == "DEFERRED" else 0)
        + len(false_positives.disputed_fps(state, root)),
        # False positives the L6 architect rejected: reported as disputed, UNCERTAIN → human.
        "disputed_fp": false_positives.disputed_fps(state, root),
        "prior_block": run_brief.prior_block_counts(state, root),
        "lessons_block": run_brief.lessons_block_count(state, root),
        "prior_brief": run_brief.prior_brief(state, root),
        "memory_attribution": run_brief.memory_attribution(state, root),
        "memory_arm": run_brief.memory_arm(state, root),
        "client": state.client, "auditors": state.auditors, "profile": state.profile,
    }
    if "pyright_advisory" in state.layers.get("L5", {}):
        summary["pyright_advisory"] = state.layers["L5"]["pyright_advisory"]
    path = deferred.runs_dir(root) / state.run_id / "summary.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        raise RecordRefused(
            f"the run summary could not be written to {path.as_posix()} "
            f"({exc.__class__.__name__}: {exc}); without it no deferred pass can find this "
            "run. Fix the cause and close again"
        ) from exc


def _write_queue(state: PipelineState, root) -> None:
    """Write the fix queue of a run that queued findings, or that made one commit of its P3s.

    The findings are the run's stored L2 rows, in plan order. One the parent run parked brings
    its attempts, which leave it one retry (see `fix_queue`).
    """
    plan = ps._stored_json(state, "L3", root)
    queued = plan.get("queue", []) if isinstance(plan, dict) else []
    head = ps._commit_of(root, "HEAD")
    batch = None
    if state.mode == "DEFERRED" and head != state.start_commit:
        branch = ps._git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
        name = branch.stdout.decode("utf-8", "replace").strip() if branch else ""
        batch = {"fix_run": state.run_id, "commit": head, "branch": name or None,
                 "test_cmds": state.layers.get("L5", {}).get("test_cmds", [])}
    if not queued and batch is None:
        return
    rows = {r["id"]: r for r in ps._stored_l2(state, root)}
    summaries, _ = deferred.load_summaries(root)
    parent = next((s for s in summaries if s["run_id"] == state.parent), {})
    prior, said = parent.get("prior_attempts", {}), parent.get("declared_parked", {})
    fix_queue.create(
        root, state.run_id, [{**rows[i], "prior_attempts": prior.get(i),
                              "parked_reason": said.get(i)} for i in queued],
        no_pr=state.no_pr, owner_session=state.owner_session, audited=state.start_commit,
        batch=batch, landing=state.landing)


def close(root: str | pathlib.Path = ".") -> pathlib.Path | None:
    """Retire a run that is complete. An incomplete or paused run is refused, not logged.

    A schema 2 run first writes its summary (see `_write_summary`); `abort` writes none, and
    neither does a 0.10.x run.
    """
    path = ps.state_path(root)
    if not path.exists():
        return None
    state = ps.load(root)
    if state is None:
        return None
    if state.paused:
        raise RecordRefused(ps._PAUSED)
    missing = ps.outstanding(state, root)
    if state.mode == "FIX":
        missing += fix_runs.close_reasons(state, root)
    if missing:
        raise RecordRefused(
            "this run is not complete: " + "; ".join(missing)
            + ". Finish it, or retire it with `python -m cca_checks pipeline abort --reason`."
        )
    if not state.legacy:
        _pooled_verdicts(state, root)  # both refuse before the queue is written
        _unfixed(state, root)
        if ps._queues(state):
            _write_queue(state, root)
        _write_summary(state, root)
        if state.mode != "FIX" or fix_runs.settle(state, root):
            _capture_pending(state, root)
    recorded = ", ".join(sorted(state.layers))
    log = core.append_log(
        root,
        f"| {core.now()} | run {state.run_id} | COMPLETE | tier {state.tier} | "
        f"layers: {recorded}{ps._unpin(state.run_id, root) if state.fix_audit else ''} |",
    )
    path.unlink()
    ps.forget_if_done(root)
    return log
