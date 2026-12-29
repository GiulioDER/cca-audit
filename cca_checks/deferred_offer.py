"""What a closed run deferred, and whether a second pass over it is offered (`pipeline deferred`).

The rules are in `deferred`; this adds what they need from git and from the open fix queue.
"""

from __future__ import annotations

import json
import pathlib

from . import deferred
from . import pipeline_state as ps
from .pipeline_state import RecordRefused, core


def _deferred_context(run_id: str, root) -> tuple[dict, list[dict], deferred.Offer]:
    """(summary, findings, Offer) for the named run, or for the newest completed one."""
    summaries, unreadable = deferred.load_summaries(root)
    if run_id:
        summary = next((s for s in summaries if s["run_id"] == run_id), None)
        if summary is None:
            # Worded apart from the no-summary refusal below: audit-fix.md D.1 takes the
            # commit-message fallback exactly when a refusal contains `--from commit:<sha>`.
            known = ", ".join(s["run_id"] for s in summaries) or "none"
            raise RecordRefused(
                f"--run {run_id!r} is not a completed run with a readable summary (completed "
                f"runs: {known}); omit --run for the newest, or name one of those"
            )
    elif audits := [s for s in summaries if s.get("mode") != "FIX"]:
        summary = audits[-1]
    elif unreadable:
        # No `commit:<sha>` fallback here: `start` refuses while any summary is unreadable, so
        # offering it would send the caller to a start that refuses.
        raise RecordRefused(
            "every run summary under .claude/audits/runs/ is unreadable; "
            + _unreadable_block(unreadable)
        )
    else:
        raise RecordRefused(
            "no completed run has a summary under .claude/audits/runs/; for a "
            "run that predates summaries, parse the Deferred section of its CCA commit into "
            "the L1 file and start with --from commit:<sha> (audit-fix.md § Second Pass)"
        )
    try:
        findings = deferred.findings_for(root, summary)
    except LookupError as exc:
        raise RecordRefused(str(exc)) from exc
    commit = summary.get("commit")
    reachable = bool(commit) and ps._is_ancestor(root, str(commit))
    offer = deferred.assess(summary, summaries, findings, commit_reachable=reachable,
                            unreadable=unreadable)
    return summary, findings, offer


def _unreadable_block(unreadable: list[str]) -> str:
    return (
        f"{len(unreadable)} run summary file(s) under .claude/audits/runs/ cannot be read "
        f"({', '.join(unreadable)}); they block a deferred start until they are fixed or "
        "moved aside"
    )


def deferred_report(run_id: str = "", root: str | pathlib.Path = ".") -> deferred.Offer:
    """What a completed run deferred, and whether a second pass is offered and advised.

    Read-only, so unreadable summaries do not stop the report. They do stop the pass:
    `start --mode DEFERRED` refuses while any exists, so the report says `offered: false`, with
    no recommendation, and gives that as its first reason. The offer must not advise a pass
    the gate will refuse.
    """
    offer = _deferred_context(run_id, root)[2]
    try:
        ps._refuse_over_open_queue(root)
    except RecordRefused as exc:
        offer.offered = False
        offer.recommendation = None
        offer.reasons.insert(0, str(exc))
    if offer.unreadable:
        offer.offered = False
        offer.recommendation = None
        offer.reasons.insert(0, _unreadable_block(offer.unreadable))
    return offer

#: The one folder `pipeline deferred --write` may write to: where the layer work files go
#: (audit-fix.md writes `.claude/audits/out/L1.json`), inside the fingerprint's exclusion.
_WRITE_DIR = f"{core.EXCLUDED}/out"


def write_deferred(output, run_id: str = "",
                   root: str | pathlib.Path = ".") -> tuple[deferred.Offer, str]:
    """Write the offered pool's full finding objects to `output`: a deferred run's L1 input.

    Refused when unreadable summaries exist (`start --mode DEFERRED` would refuse the run this
    file is for), when the pass is not offered (naming any other pools that still are, so an
    empty newest run does not dead-end), and when `output`, resolved, lies outside
    `.claude/audits/out/`.
    """
    _, findings, offer = _deferred_context(run_id, root)
    if offer.unreadable:
        raise RecordRefused(_unreadable_block(offer.unreadable))
    if not offer.offered:
        older = ""
        if offer.other_pools:
            older = (f"; other pools still on offer: {', '.join(offer.other_pools)}; "
                     f"pass --run {offer.other_pools[-1]}")
        raise RecordRefused(
            f"run {offer.run_id}'s deferred findings are not offered: {offer.reasons[0]}" + older
        )
    path = pathlib.Path(output)
    if not path.is_absolute():
        path = pathlib.Path(root) / path
    # An allowlist, not a deny list: `.claude/audits/` also holds the run state, the stored
    # runs, the disposition ledger and the execution log, and an L1 file written over any of
    # them destroys the record. `_inside` resolves both paths, so `out/../x` is not inside.
    if not core._inside(str(path), str(pathlib.Path(root) / _WRITE_DIR)):
        raise RecordRefused(
            f"--write {output} is outside {_WRITE_DIR}/, the one folder it may write to; "
            f"write the L1 file there, for example {_WRITE_DIR}/L1.json"
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(findings, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise RecordRefused(
            f"--write {output} could not be written ({exc.__class__.__name__}: {exc}); "
            f"name a file under {_WRITE_DIR}/"
        ) from exc
    return offer, str(path)
