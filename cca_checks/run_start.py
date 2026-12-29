"""Opening a run: every reason `pipeline start` is refused, then the first state it writes.

A refusal comes before anything is written, except in a FIX run, whose opening
(`fix_runs.open_run`) can refuse after it has changed the checkout and the queue.
"""

from __future__ import annotations

import os
import pathlib
import re

from . import deferred, dispatch_receipts, fix_runs
from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core

#: What `--from commit:<sha>` may hold: an abbreviated or full object name, never a revision
#: expression. `HEAD`, `-x`, `main~2` and `a..b` are all things `git rev-parse` would accept
#: or read as an option, so the form is checked before git sees it. Up to 64 characters: a
#: SHA-256 repository names its objects with 64.
_COMMIT_SHA = re.compile(r"[0-9A-Fa-f]{7,64}")


def _deferred_parent(tier: str, no_fix: bool, parent: str, root) -> tuple[str, str | None]:
    """Check the run a DEFERRED run follows; return (parent as stored, base_commit).

    A run id is held to every rule in `deferred.why_not_offered`. `commit:<sha>` is for a run
    that left no summary, so a sha that is the commit of a run that did leave one is refused:
    it would otherwise skip those rules (a pool already taken, a deferred parent). The
    inherited base is resolved here, not copied, because the summary is a file a person can
    edit. Unreadable summaries refuse the start (fail closed): one of them might be
    the child that already took the pool.
    """
    if not parent:
        raise RecordRefused(
            "--mode DEFERRED needs --from <run_id>: the completed run whose deferred findings "
            "this run takes (`python -m cca_checks pipeline deferred` names it)"
        )
    if tier == "FAST":
        raise RecordRefused(
            "a DEFERRED run cannot be FAST: FAST verifies P1 findings only, and every "
            "deferred finding is verified before it is edited; start it STANDARD or DEEP"
        )
    if no_fix:
        raise RecordRefused(
            "a DEFERRED run exists to fix; to list the deferred findings without edits, run "
            "`python -m cca_checks pipeline deferred` instead"
        )
    summaries, unreadable = deferred.load_summaries(root)
    if unreadable:
        raise RecordRefused(
            f"{len(unreadable)} run summary file(s) under .claude/audits/runs/ cannot be read "
            f"({', '.join(unreadable)}), so it cannot be known whether a pool was already "
            "taken; fix or move them, then start again"
        )
    if parent.startswith("commit:"):
        rev = parent.removeprefix("commit:")
        if not _COMMIT_SHA.fullmatch(rev):
            raise RecordRefused(
                f"--from {parent} is not of the form commit:<sha>, where <sha> is 7 to 64 "
                "hexadecimal characters"
            )
        sha = ps._commit_of(root, rev)
        if sha is None or not ps._is_ancestor(root, sha):
            raise RecordRefused(
                f"--from {parent} does not name a commit that is an ancestor of HEAD"
            )
        owners = [s["run_id"] for s in summaries if s.get("commit") == sha]
        if owners:
            raise RecordRefused(
                f"--from {parent} is the commit of completed run {', '.join(owners)}, which has "
                f"a summary; use --from {owners[0]} so that run's own rules apply"
            )
        stored = f"commit:{sha}"
        child = deferred.consumed_by(stored, summaries)
        if child:
            raise RecordRefused(f"deferred run {child} already took the findings of {stored}")
        return stored, None
    summary = next((s for s in summaries if s["run_id"] == parent), None)
    if summary is None:
        raise RecordRefused(
            f"no completed run {parent!r} has a summary under .claude/audits/runs/; "
            "`pipeline deferred` names the runs that do, and a run that predates summaries "
            "is taken by the commit-message fallback of audit-fix.md § Second Pass"
        )
    why_not = deferred.why_not_offered(summary, summaries)
    if why_not:
        raise RecordRefused(f"run {parent} cannot be followed up: {why_not}")
    inherited = summary.get("base_commit")
    base_commit = ps._commit_of(root, inherited) if isinstance(inherited, str) else None
    return parent, base_commit


def _check_choices(tier: str, mode: str, profile: str) -> None:
    """Refuse a tier, mode or profile that does not exist, and a LITE run of anything but a diff."""
    if tier not in ps.TIERS:
        raise ValueError(f"unknown tier {tier!r} (expected one of {', '.join(ps.TIERS)})")
    if mode not in ps.MODES:
        raise ValueError(f"unknown mode {mode!r} (expected one of {', '.join(ps.MODES)})")
    if tier == "LITE" and mode != "DIFF":
        raise RecordRefused(
            f"a LITE run audits a diff only: --mode {mode} needs an auditor (L0.4 viability, or "
            "a deferred pool verified before it is edited); start it STANDARD or DEEP"
        )
    if profile not in ps.PROFILES:
        raise RecordRefused(
            f"unknown profile {profile!r} (expected one of {', '.join(ps.PROFILES)})")


def _check_options(mode: str, parent: str, base: str, no_fix: bool, run_id: str) -> None:
    """Refuse an option that `mode` does not take, and a run id that cannot name a directory."""
    if parent and mode not in ("DEFERRED", "FIX"):
        raise RecordRefused(
            f"--from names the run a DEFERRED or FIX run follows; it is refused with --mode "
            f"{mode}"
        )
    if mode in ("DEFERRED", "FIX") and base != "HEAD":
        raise RecordRefused(
            f"--base {base} is refused with --mode {mode}: the run takes its parent's base, "
            "so there is no diff base to choose"
        )
    if mode == "FIX" and no_fix:
        raise RecordRefused("--no-fix is refused with --mode FIX, a run that exists to fix")
    if run_id and (not ps._RUN_ID.fullmatch(run_id) or run_id in (".", "..")):
        raise RecordRefused(
            f"run id {run_id!r} is refused: it names the directory "
            ".claude/audits/runs/<run_id>/, so use only letters, digits, `.`, `_` and `-`"
        )


def _refuse_while_busy(mode: str, no_fix: bool, root) -> None:
    """Refuse a run over an open one, or over the fixes an earlier audit still has to make."""
    if ps.state_path(root).exists():
        raise RecordRefused(
            "a CCA run is already open in this checkout; starting another would replace it "
            "and discard what it recorded. Finish it with `python -m cca_checks pipeline "
            "close`, or retire it with `python -m cca_checks pipeline abort --reason "
            '"<why>"`'
        )
    if mode != "FIX":
        ps._refuse_over_open_queue(root)
        if not no_fix:
            fix_runs.refuse_fix_branch(root)


def _unused_id(run_id: str, stamp: str, root) -> str:
    """The new run's id, `run_id` or one made from `stamp`; one an earlier run used is refused."""
    new_id = run_id or stamp.replace(":", "").replace("-", "")
    if (deferred.runs_dir(root) / new_id / "summary.json").exists():
        raise RecordRefused(
            f"run id {new_id!r} already names a completed run under .claude/audits/runs/; "
            "pick another --run-id, so that run's stored work is not overwritten"
        )
    if (deferred.runs_dir(root) / new_id).exists() or ps._ledger_mentions(root, new_id):
        # A reused id would count the earlier run's ledger rows toward this run's L2.5
        # and overwrite its stored outputs.
        raise RecordRefused(
            f"run id {new_id!r} was used by an earlier run (its outputs or ledger rows "
            "exist); start with a new --run-id"
        )
    return new_id


def _diff_base(base: str, root) -> str | None:
    """The sha of the revision the audited diff is taken against; None when HEAD has no commit."""
    base_commit = ps._commit_of(root, base)
    if base_commit is None and base != "HEAD":
        raise RecordRefused(
            f"--base {base} does not name a commit; pass the revision the audited diff "
            "is taken against (HEAD, or HEAD~N for `commit N`)"
        )
    return base_commit


def start(tier: str, mode: str = "DIFF", *, no_fix: bool = False, run_id: str = "",
          base: str = "HEAD", parent: str = "", client: str | None = None,
          auditors: list[str] | None = None, profile: str = "full", no_pr: bool = False,
          finding: str = "", root: str | pathlib.Path = ".") -> PipelineState:
    """Open a run: at Step 0.6, or at Step 0.4 for a hunt.

    Refused while a state file exists, readable or not. Overwriting an open run would
    re-baseline `base_tree` over its edits (so a run with no fixes recorded would stop
    owing L4 onward), drop an L0.4 recorded by a hunt, reset `stop_refusals`, and leave
    no trail. Retiring a run is `abort()`, which is explicit and logged. `base` is the
    revision the audited diff is taken against; its sha is stored as `base_commit`. A run id
    that already names a completed run (one holding a `summary.json`) is refused, so the
    stored work a later deferred pass reads is never overwritten; so is any id an earlier run
    left stored outputs or ledger rows under, whose rows would count toward this run's L2.5.

    A DEFERRED run names the run it follows in `parent` (a run id, or `commit:<sha>` for a
    run that left no summary). `_deferred_parent` checks it; the run then takes that run's
    `base_commit` (None when it no longer resolves) rather than resolving `base`, and `parent`
    is stored as given by that check. `parent` is refused in any other mode, and `base` is
    refused in DEFERRED mode.

    A FIX run fixes `finding`, the next one in the queue of the audit run `parent`, whose tier it
    takes; `fix_runs.open_run` opens it.
    """
    tier = tier.upper()
    mode = mode.upper()
    if finding and mode != "FIX":
        raise RecordRefused(f"--finding names what a FIX run fixes; it is refused with --mode "
                            f"{mode}")
    if mode == "FIX":
        tier = fix_runs.tier_of(tier, parent, root)
    _check_choices(tier, mode, profile)
    try:
        auditors = dispatch_receipts.scope(client, mode, auditors or [], tier, profile)
    except ValueError as exc:
        raise RecordRefused(str(exc)) from exc
    _check_options(mode, parent, base, no_fix, run_id)
    _refuse_while_busy(mode, no_fix, root)
    stamp = core.now()
    new_id = _unused_id(run_id, stamp, root)
    owner_session = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
    if mode == "FIX":
        state = fix_runs.open_run(new_id, parent, finding, tier=tier, started=stamp,
                                  client=client, owner_session=owner_session, no_pr=no_pr,
                                  root=root)
        ps._registry("register", root, state.run_id)
        return state
    where = None
    if mode == "DEFERRED":
        stored_parent, base_commit = _deferred_parent(tier, no_fix, parent, root)
        where = fix_runs.landing_of_deferred(new_id, no_pr=no_pr, root=root)
    else:
        stored_parent, base_commit = None, _diff_base(base, root)
    state = PipelineState(
        run_id=new_id, tier=tier,
        mode=mode, no_fix=no_fix, started_utc=stamp,
        schema=core.SCHEMA, base_tree=core.fingerprint(root), base_commit=base_commit,
        fix_audit=True,
        parent=stored_parent,
        owner_session=owner_session,
        client=client, auditors=auditors, profile=profile,
        per_bug=True, no_pr=no_pr, start_commit=ps._commit_of(root, "HEAD"),
        landing=where,
    )
    ps._write(state, root)
    ps._registry("register", root, state.run_id)
    return state
