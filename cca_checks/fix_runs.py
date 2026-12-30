"""A fix run: one queued finding, from the audit's verdict to one commit.

`pipeline start --mode FIX --from <audit run> --finding <id>` opens it. L1 to L3 are carried over
from the audit run, for that one finding, so what the run owes is the fix and every gate on it.
`run_start`, `run_record` and `run_close` call in here for what only a fix run does.
"""

from __future__ import annotations

import json
import shlex
import sys
from dataclasses import asdict
from functools import partial

from . import deferred, fix_queue, landing, layer_outputs
from . import pipeline_state as ps
from .bugs.github import gh

#: The layers an audit run settles once for all its findings.
CARRIED = ("L0.4", "L1", "L2", "L2.6", "L3")
#: How a fix run may end without a fix; each is the status its finding takes in the queue.
ENDS = ("parked", "blocked", "dropped")
#: Seconds for `gh` when the fetch before it failed, perhaps only after `landing.FETCH_LIMIT_S`: the
#: clients cut a shell command off after two minutes.
GH_AFTER_FAILED_FETCH_S = 30
_SHELL = set("();<>|&")
_KEEP_LOCAL = ("`python -m cca_checks pipeline queue refresh --no-pr`, which does it for every "
               "queue that was not stopped")
#: How to go on without a push, before the first fix is committed and after it.
_PUBLISH_NOTHING = ("publish nothing (start with --no-pr or, for a fix that is committed, run "
                    f"{_KEEP_LOCAL})")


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
            f"({halted.get('reason')}); carry on with `python -m cca_checks pipeline queue resume "
            f"--run {parent}`"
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


def refuse_fix_branch(root) -> None:
    """Refuse to start other work on the branch one queued fix was made on: its commits would
    land in that fix's pull request."""
    for queue in fix_queue.all_queues(root):
        if queue["landing"] != "pr":
            continue
        branch = landing.current_branch(root)
        if branch is not None and branch in [e["branch"] for e in queue["entries"]]:
            back = queue["start_branch"] or f"--detach {queue['base']}"
            raise ps.RecordRefused(
                f"{branch} is checked out, the branch of one fix of run {queue['run_id']}, and "
                f"what this run fixes would land on it; go back with `git switch {back}` and start "
                "again")


def _refuse_other_code(root, queue: dict) -> None:
    """The first fix run decides where the fixes land from what is checked out, so that must be
    the audited code, or later work on top of it."""
    refuse_fix_branch(root)
    audited = queue["audited"]
    if audited is not None and not landing.is_ancestor(root, audited, "HEAD"):
        raise ps.RecordRefused(
            f"what is checked out does not hold the audited commit {audited[:12]}, so the findings "
            f"of run {queue['run_id']} may not be in it; switch to the branch that was audited and "
            "start again")


def refresh_origin(root) -> landing.Fetched:
    """Fetch origin's default branch, and say so on stderr when that failed."""
    fetched = landing.fetch(root)
    if fetched.note:
        print(f"note: {fetched.note}", file=sys.stderr)
    return fetched


def _stop_command(run_id: str) -> str:
    return f'python -m cca_checks pipeline queue stop --run {run_id} --reason "<why>"'


def _refuse_rewritten(root, run_id: str, commit: str, since: str = "") -> None:
    """Refuse when the default branch held `commit`, at `since` or later when that is given, and no
    longer does. One that never held it is no reason to refuse, so its tip alone does not decide."""
    tip = landing.default_tip(root)
    if tip is None or landing.is_ancestor(root, commit, tip) \
            or not landing.once_held(root, commit, since):
        return
    raise ps.RecordRefused(
        f"the default branch once held {commit[:12]} and no longer does: its history was "
        "rewritten, origin names another repository now, or this clone is shallow (then run "
        f"`git fetch --unshallow`). The findings of run {run_id} may not be in it; end the queue "
        f"with `{_stop_command(run_id)}` and audit the code again")


def _refuse_unknown_default(root, fetched: landing.Fetched) -> None:
    if not fetched.no_default and landing.knows_origins_default(root):
        return
    raise ps.RecordRefused(
        "origin's default branch is not known: origin named none, or it could not be fetched, so "
        "what a push of the fixes would publish is unknown. When origin has no commits yet, push "
        "that branch there first. "
        "Otherwise run `git fetch origin +refs/heads/<name>:refs/remotes/origin/<name>` and "
        f"`git remote set-head origin <name>` with its name. Then run the refused command "
        f"again, or {_PUBLISH_NOTHING}")


def refuse_unpublishable(root, queue: dict, commit: str, fetched: landing.Fetched) -> None:
    """Refuse to publish a fix made on top of `commit` when origin's default branch is not known, or
    when it lacks `commit` and what was checked out as the landing was decided was a detached HEAD
    or the branch that is the default one now. The commits of any other branch are published with
    its fixes, also when it was the default one then.

    Refused too are fixes that are commits on the default branch itself: the clone took another
    branch for the default when that landing was decided, or the default branch has changed since.

    Refused as rewritten is a `commit` that the default branch once held and no longer does, but not
    for fixes that are commits on a feature branch: the default branch may have lost it before the
    audit, which `_decide` allows.
    """
    _refuse_unknown_default(root, fetched)
    branch, run_id = queue["start_branch"], queue["run_id"]
    if queue["landing"] == "pr" or landing.is_origins_default(root, branch):
        _refuse_rewritten(root, run_id, commit)
    if queue["landing"] == "commit" and landing.is_origins_default(root, branch):
        raise ps.RecordRefused(
            f"{branch} is origin's default branch and the fixes are commits on it, so a push would "
            f"put them there without a pull request. Publish nothing with {_KEEP_LOCAL}; or push "
            f"the branch under another name with `git push origin {branch}:refs/heads/<name>`, "
            "which carries every commit on it that origin lacks, open a pull request from that, "
            "and record it with `python -m cca_checks pipeline queue opened <finding> "
            f"--run {run_id} --pr <number>`")
    if landing.is_ancestor(root, commit, str(landing.default_tip(root))) \
            or branch is not None and not landing.is_origins_default(root, branch):
        return
    target = f"origin's {branch}" if branch else "the default branch"
    raise ps.RecordRefused(
        f"{branch or 'a detached HEAD'} was checked out when it was decided where the fixes "
        f"land. It held commits that {target} does not, {commit[:12]} among them, and every pull "
        f"request would carry them. Bring them to {target} as they are, not squashed or rebased, "
        f"{_PUBLISH_NOTHING}, or end the queue with `{_stop_command(run_id)}`")


def _decide(root, fetched: landing.Fetched, *, no_pr: bool, queue: dict | None = None,
            since: str = "") -> landing.Landing:
    """Where the fixes land. The one place that is decided, on origin's default branch as `fetched`.

    The audit of `queue` started at `since`, so a default branch that has lost what is checked out
    since then is refused. A deferred run judges what is checked out itself, and has no queue yet.
    """
    if queue is not None and landing.knows_origins_default(root):
        _refuse_rewritten(root, queue["run_id"], landing.head(root), since=since)
    run = partial(gh, timeout=GH_AFTER_FAILED_FETCH_S) if fetched.note else None
    where = landing.decide(root, no_pr=no_pr, run=run)
    if not where.local_only:
        _refuse_unknown_default(root, fetched)
    return where


def landing_of_deferred(run_id: str, *, no_pr: bool, root) -> dict:
    """Where a DEFERRED run's P3 commit and its queue will land, as `landing.Landing` holds it."""
    _refuse_uncommitted(root)
    try:
        landing.branch_name(root, run_id, "P3")
        return asdict(_decide(root, refresh_origin(root), no_pr=no_pr))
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


def _base_of(root, queue: dict, fetched: landing.Fetched, *, local_only: bool) -> str:
    """The commit a fix on a branch of its own starts from: the tip of the default branch, as last
    fetched, when it holds the audited commit.

    Otherwise it is `base`, the commit that was checked out when the landing was decided: in a
    clone without a default branch, and in one that did not know its default branch at that time.
    Refused are a default branch that once held the audited commit and, for a queue that publishes,
    what `refuse_unpublishable` names.
    """
    if not local_only:
        _refuse_unknown_default(root, fetched)
    tip = landing.default_tip(root)
    if tip is None:
        return queue["base"]
    audited, run_id = queue["audited"] or queue["base"], queue["run_id"]
    if landing.is_ancestor(root, audited, tip):
        return tip
    _refuse_rewritten(root, run_id, audited)
    if not local_only:
        refuse_unpublishable(root, queue, audited, fetched)
    print(f"note: the default branch does not hold the audited commit {audited[:12]}, so the fix "
          f"starts from {queue['base'][:12]}, the commit checked out when it was decided where the "
          "fixes land; its branch also carries the commits the default branch lacks",
          file=sys.stderr)
    return queue["base"]


def _enter(root, queue: dict, entry: dict, base: str | None) -> str:
    """Check out where this fix is made; returns the branch it is made on. `base` is where a
    branch of its own starts, None for a commit on the audited branch."""
    if base is not None:
        return landing.enter_branch(root, queue["run_id"], entry["id"], base)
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
             client: str | None, owner_session: str | None, no_pr: bool,
             root) -> ps.PipelineState:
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
        decided = {}
        if queue["landing"] is None:
            _refuse_other_code(root, queue)
        fetched = refresh_origin(root) if queue["landing"] != "commit" else landing.Fetched("")
        if queue["landing"] is None:
            where = _decide(root, fetched, no_pr=no_pr or queue["no_pr"], queue=queue,
                            since=summary.get("started_utc") or summary["completed_utc"])
            decided = {"landing": where.kind, "base": where.base,
                       "start_branch": where.start_branch, "local_only": where.local_only}
            queue = {**queue, **decided}
        base = _base_of(root, queue, fetched, local_only=no_pr or bool(queue["local_only"])) \
            if queue["landing"] == "pr" else None
        if decided:
            queue = fix_queue.update(root, parent, **decided)
        if no_pr:
            queue = fix_queue.keep_local(root, parent)
        before = landing.current_branch(root), landing.head(root)
        branch = _enter(root, queue, entry, base)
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
        # A run started is progress, so the Stop hook's refusals for this queue start again.
        fix_queue.update(root, parent, stop_refusals=0, stop_logged=False,
                         owner_session=owner_session or queue["owner_session"])
    except BaseException:
        ps.state_path(root).unlink(missing_ok=True)
        landing.leave(root, *before)
        raise
    return state


def test_commands(given: list[str]) -> list[list[str]]:
    """The commands L5 ran, split into arguments. They run again, without a shell, on the merge of
    this fix with the open ones, so one that needs a shell is refused here."""
    if not given:
        raise ps.RecordRefused(
            'L5 of this run needs --test-cmd "<command>", once per test command it ran: the commit '
            "is tested again together with the other open fixes before its pull request opens"
        )
    commands = []
    for text in given:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        lexer.escape = ""  # a Windows path keeps its backslashes
        try:
            words = list(lexer)
        except ValueError as exc:
            raise ps.RecordRefused(f"--test-cmd {text!r} cannot be split: {exc}") from exc
        shell = [w for w in words if set(w) <= _SHELL] + [w for w in words[:1] if "=" in w]
        if not words or shell:
            raise ps.RecordRefused(
                f"--test-cmd {text!r} uses {' '.join(shell) or 'no program'}; it runs without "
                "a shell, so give one program with its arguments, and --test-cmd again for the next"
            )
        commands.append(words)
    return commands


def end(kind: str, reason: str, root=".") -> ps.PipelineState:
    """End the open fix run without a fix. The run then owes only the revert.

    `parked` needs the attempts its outcome row gives, which the next try is briefed with.
    `dropped` is the new verdict's to give: STALE, FALSE_POSITIVE or DUPLICATE at L2.5.
    """
    state = ps.load(root)
    if state is None or state.mode != "FIX":
        raise ps.RecordRefused("no fix run is open; `end-fix` ends one that --mode FIX started")
    if state.paused:
        raise ps.RecordRefused(ps._PAUSED)
    ended = {"as": kind, "reason": reason, "at": ps.core.now()}
    if kind == "parked":
        l4 = ps._stored_json(state, "L4", root)
        try:
            attempts = deferred.parked_attempts(
                root, state.run_id, layer_outputs.l4_fixes(l4) if l4 is not None else [])
        except ValueError as exc:
            raise ps.RecordRefused(str(exc)) from exc
        if state.finding not in attempts:
            raise ps.RecordRefused(
                f"no parked outcome row of run {state.run_id} names the fix of {state.finding}; "
                "append it to the ledger with its attempts first (Step 6), so the next try knows "
                "what failed"
            )
        ended["attempts"] = attempts[state.finding]
    elif kind == "dropped":
        counts = (state.layers.get("L2.5") or {}).get("counts") or {}
        if not any(counts.get(k) for k in ("fp", "stale", "duplicate", "prior_fp")):
            raise ps.RecordRefused(
                f"{state.finding} is dropped only when L2.5 of this run found it STALE, "
                "FALSE_POSITIVE or DUPLICATE; end it as parked or blocked"
            )
    state.ended = ended
    ps._write(state, root)
    return state


def close_reasons(state: ps.PipelineState, root) -> list[str]:
    """Why the commits this fix run made do not let it close: exactly one, or none if it ended."""
    base = str(state.start_commit)
    try:
        made = landing.commits_since(root, base)
        left = landing.uncommitted(root)
        branch, kept = landing.current_branch(root), landing.is_ancestor(root, base, "HEAD")
        queue = fix_queue.required(root, str(state.parent))
        fixed_on = fix_queue.entry_of(queue, str(state.finding))["branch"]
    except (fix_queue.QueueError, landing.LandingError) as exc:
        return [str(exc)]
    wanted = 0 if state.ended else 1
    reasons = [] if made == wanted else [
        f"it made {made} commits since {base[:12]} and must make {wanted}"]
    if wanted and branch != fixed_on:
        reasons.append(f"{branch or 'a detached HEAD'} is checked out, not {fixed_on}, the branch "
                       "this fix is published from")
    if not kept:
        reasons.append(f"what is checked out no longer holds {base[:12]}, the commit it started "
                       "from; add the fix's commit on top of that one")
    if left:
        reasons.append(f"uncommitted changes are left in {', '.join(left[:5])}")
    return reasons


def settle(state: ps.PipelineState, root) -> bool:
    """Give the finding its status as the run closes. True when the run is captured for the bug
    ledger now: it made a fix that nothing will push. Any other fix is captured once it lands."""
    parent, finding = str(state.parent), str(state.finding)
    try:
        queue = fix_queue.required(root, parent)
        entry = fix_queue.entry_of(queue, finding)
        if entry["status"] != "fixing" or entry["fix_run"] != state.run_id:
            return False
        if state.ended:
            fields = {k: state.ended[k] for k in ("reason", "attempts") if k in state.ended}
            fix_queue.move(root, parent, finding, state.ended["as"], **fields)
            return False
        # Kept here because closing the run deletes its state, and both are needed to land it.
        fix_queue.move(root, parent, finding, "committed", commit=landing.head(root),
                       test_cmds=state.layers["L5"].get("test_cmds", []),
                       verdict=str(state.layers["L6"].get("detail", "")))
    except (fix_queue.QueueError, landing.LandingError) as exc:
        raise ps.RecordRefused(str(exc)) from exc
    return bool(queue["local_only"])


def skip_aborted(state: ps.PipelineState, reason: str, root) -> str:
    """Mark the finding of an aborted fix run `skipped`, so it does not hold up the next one.

    Returns a note for the run log. A queue that cannot be changed never stops an abort, which is
    the way out of a broken run: the note and stderr say so instead.
    """
    try:
        fix_queue.move(root, str(state.parent), str(state.finding), "skipped", reason=reason)
    except fix_queue.QueueError as exc:
        print(f"warning: the fix queue was not updated: {exc}", file=sys.stderr)
        return f"; fix queue not updated: {exc}"
    return ""
