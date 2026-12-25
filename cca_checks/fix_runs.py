"""A fix run: one queued finding, from the audit's verdict to one commit.

`pipeline start --mode FIX --from <audit run> --finding <id>` opens it. L1 to L3 are carried over
from the audit run, for that one finding, so what the run owes is the fix and every gate on it.
`pipeline_state` owns the run state and calls in here for what only a fix run does.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from . import deferred, fix_queue, landing
from . import pipeline_state as ps

#: The layers an audit run settles once for all its findings.
CARRIED = ("L0.4", "L1", "L2", "L2.6", "L3")


def _audit_summary(root, run_id: str) -> dict:
    summaries, _ = deferred.load_summaries(root)
    summary = next((s for s in summaries if s["run_id"] == run_id), None)
    if summary is None:
        raise ps.RecordRefused(
            f"--mode FIX needs --from <run_id>, the closed audit run whose queue holds the "
            f"finding; no readable summary names run {run_id!r}"
        )
    return summary


def tier_of(tier: str, parent: str, root) -> str:
    """The tier of a fix run is its audit run's; a different one given by hand is refused."""
    audited = str(_audit_summary(root, parent).get("tier", "")).upper()
    if tier and tier != audited:
        raise ps.RecordRefused(
            f"--tier {tier} is refused: a fix run takes the tier of its audit run, {audited}"
        )
    return audited


def _next_entry(root, parent: str, finding: str) -> tuple[dict, dict]:
    queue = fix_queue.required(root, parent)
    halted = queue["stopped"] or queue["paused"]
    if halted:
        raise ps.RecordRefused(
            f"the fix queue of run {parent} was {'stopped' if queue['stopped'] else 'paused'} "
            f"({halted.get('reason')}); carry on with `python -m cca_checks pipeline queue resume`"
        )
    entry = fix_queue.next_pending(queue)
    if entry is None or entry["id"] != finding:
        wanted = f"the next one is {entry['id']}" if entry else "none is left to fix"
        raise ps.RecordRefused(
            f"finding {finding!r} is not next in the fix queue of run {parent}: {wanted}"
        )
    return queue, entry


def _refuse_uncommitted(root) -> None:
    paths = landing.uncommitted(root)
    if paths:
        more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
        raise ps.RecordRefused(
            f"the working tree has uncommitted changes ({', '.join(paths[:5])}{more}), which the "
            "fix's commit would carry with it; ask the user whether to commit them first, then "
            "start again"
        )


def landing_of_deferred(run_id: str, *, no_pr: bool, root) -> dict:
    """Where a DEFERRED run's P3 commit and its queue will land, as `landing.Landing` holds it."""
    _refuse_uncommitted(root)
    try:
        landing.branch_name(root, run_id, "P3")
        return asdict(landing.decide(root, no_pr=no_pr))
    except landing.LandingError as exc:
        raise ps.RecordRefused(str(exc)) from exc


def enter_p3_branch(run_id: str, where: dict, root) -> None:
    """Before a DEFERRED run edits: its P3 fixes are one commit, on a branch of their own when
    they land as a pull request."""
    if where["kind"] != "pr":
        return
    try:
        landing.enter_branch(root, run_id, "P3", where["base"])
    except landing.LandingError as exc:
        raise ps.RecordRefused(str(exc)) from exc


def _enter(root, queue: dict, entry: dict) -> str:
    """Check out where this fix is made; returns the branch it is made on."""
    if queue["landing"] == "pr":
        return landing.enter_branch(root, queue["run_id"], entry["id"],
                                    entry["base"] or queue["base"])
    if landing.current_branch(root) != queue["start_branch"]:
        raise ps.RecordRefused(
            f"the fixes of run {queue['run_id']} are commits on {queue['start_branch']}, which is "
            "not checked out; switch to it and start again"
        )
    return queue["start_branch"]


def _carry(state: ps.PipelineState, layer: str, value: object, root, **counts: int) -> None:
    state.seq += 1
    state.layers[layer] = {
        "status": "done", "detail": f"carried from {state.parent}", "at": ps.core.now(),
        "seq": state.seq, "source": "carried", "counts": counts,
        "output": ps._store_output(state, layer, json.dumps(value).encode("utf-8"), root),
    }


def carry_plan(state: ps.PipelineState, tree: str | None, root) -> None:
    """Record L3, the plan to fix this one finding, against the tree the fix starts from."""
    ps._store_prefix_tree(state, tree, root)
    _carry(state, "L3", {"to_fix": [state.finding], "queue": [], "deferred": []}, root, to_fix=1)


def _stored_row(root, run_id: str, layer: str, finding: str) -> dict:
    path = deferred.runs_dir(root) / run_id / f"{layer}.json"
    try:
        rows = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ps.RecordRefused(
            f"the audit run's {layer} at {path.as_posix()} cannot be read "
            f"({exc.__class__.__name__}: {exc}); restore it, or skip the finding"
        ) from exc
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == finding), None) \
        if isinstance(rows, list) else None
    if row is None:
        raise ps.RecordRefused(f"the audit run's {layer} at {path.as_posix()} lacks {finding}")
    return row


def _same_file(root, before: str | None, after: str | None, file: str) -> bool:
    """Whether `file` is the same bytes in both trees. Unknown is never the same."""
    def blob(tree: str | None) -> bytes:
        done = ps._git(root, "rev-parse", "--verify", "--quiet",
                       f"{tree}:./{file.replace(chr(92), '/')}") if tree else None
        return done.stdout.strip() if done is not None and done.returncode == 0 else b""
    return blob(before) != b"" and blob(before) == blob(after)


def open_run(run_id: str, parent: str, finding: str, *, tier: str, started: str,
             client: str | None, owner_session: str | None, root) -> ps.PipelineState:
    """Open the fix run of `finding`, on the branch its fix lands on.

    Every refusal comes before the checkout or the queue changes; a failure after that puts the
    checkout back.
    """
    try:
        queue, entry = _next_entry(root, parent, finding)
        summary = _audit_summary(root, parent)
        row = _stored_row(root, parent, "L2", finding)
        verdict = _stored_row(root, parent, "L2.5", finding)
        landing.branch_name(root, parent, finding)
        _refuse_uncommitted(root)
        if queue["landing"] is None:
            where = landing.decide(root, no_pr=queue["no_pr"])
            queue = fix_queue.update(root, parent, landing=where.kind, base=where.base,
                                     start_branch=where.start_branch, local_only=where.local_only)
        before = landing.current_branch(root), landing.head(root)
        branch = _enter(root, queue, entry)
    except (fix_queue.QueueError, landing.LandingError) as exc:
        raise ps.RecordRefused(str(exc)) from exc
    try:
        tree, commit = ps.core.fingerprint(root), landing.head(root)
        if tree is None:
            raise ps.RecordRefused(
                "the working tree could not be fingerprinted (git missing from PATH, older than "
                "2.31, or timed out), so no later layer could be shown current"
            )
        state = ps.PipelineState(
            run_id=run_id, tier=tier, mode="FIX", started_utc=started, schema=ps.core.SCHEMA,
            base_tree=tree, base_commit=commit, start_commit=commit, fix_audit=True, per_bug=True,
            no_pr=queue["no_pr"], parent=parent, finding=finding, owner_session=owner_session,
            client=client,
        )
        _carry(state, "L1", [row], root)
        _carry(state, "L2", [row], root, unique=1)
        if _same_file(root, summary.get("base_tree"), tree, str(row["file"])):
            _carry(state, "L2.5", [verdict], root, confirmed=1, fp=0, uncertain=0, duplicate=0)
            carry_plan(state, tree, root)
        ps._write(state, root)
        fix_queue.move(root, parent, finding, "fixing", fix_run=run_id, branch=branch, base=commit)
        if owner_session:
            fix_queue.update(root, parent, owner_session=owner_session)
    except BaseException:
        ps.state_path(root).unlink(missing_ok=True)
        landing.leave(root, *before)
        raise
    return state
