"""The `pipeline` subcommand: the CLI over the run state and the steps that change it.

The pipeline's own bookkeeping. Not a checker and never a Verdict: it records which
LAYERS of /audit-fix were reached, so the commit gate in
cca_checks/plugin/hooks/cca_pipeline_guard.py can refuse a commit from a run that
skipped one. Every other subcommand answers a question about the code; this one
answers a question about the audit, which is why it lives apart from them.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import (
    checkpoint_gate,
    deferred_offer,
    fix_runs,
    pipeline_state,
    queue_steps,
    run_close,
    run_pause,
    run_record,
    run_start,
)
from .bugs.github import GhError

_QUEUE_STEPS = {
    "check": "merge a committed fix with the default branch and the open fixes, run their "
             "tests, and print the commands that publish it",
    "opened": "record the pull request that holds a fix",
    "hold": "set aside a fix whose push or pull request was refused, until the queue is continued",
    "refresh": "list what can move now that pull requests have merged",
    "update": "merge the branch an open pull request targets into it; only a changelog conflict is "
              "resolved",
    "skip": "leave a finding out until the queue is continued",
    "pause": "let the session stop before the queue is finished",
    "resume": "carry on with a paused or stopped queue",
    "stop": "end a queue where it stands",
}


def _queue_step(a):
    if a.step is None:
        return queue_steps.report(a.root)
    if a.step == "check":
        return queue_steps.check(a.root, a.finding, run_id=a.run, untested=a.tests_unavailable)
    if a.step == "opened":
        return {"opened": queue_steps.opened(a.root, a.finding, a.pr, run_id=a.run)}
    if a.step == "hold":
        return {"held": queue_steps.hold(a.root, a.finding, a.reason, run_id=a.run)}
    if a.step == "refresh":
        return {"actions": queue_steps.refresh(a.root, no_pr=a.no_pr)}
    if a.step == "update":
        return queue_steps.update(a.root, a.finding, run_id=a.run)
    if a.step == "skip":
        return queue_steps.skip(a.root, a.finding, a.reason, run_id=a.run)
    if a.step == "resume":
        return queue_steps.resume(a.root, run_id=a.run)
    change = queue_steps.pause if a.step == "pause" else queue_steps.stop
    return change(a.root, a.reason, run_id=a.run)


def _add_start(plsub) -> None:
    p = plsub.add_parser(
        "start", help="open a run (call at Step 0.6, once the tier is known)"
    )
    p.add_argument("--tier", default="", choices=sorted(pipeline_state.TIERS),
                   help="required but for --mode FIX, which takes its audit run's")
    p.add_argument("--mode", default="DIFF", choices=list(pipeline_state.MODES))
    p.add_argument("--base", default="HEAD",
                   help="the revision the audited diff is taken against (HEAD~N for "
                        "`commit N`); stored as the run's base_commit. Refused with "
                        "--mode DEFERRED, which takes its parent's base")
    p.add_argument("--from", dest="parent", default="",
                   help="--mode DEFERRED: the completed run (or commit:<sha>) whose "
                        "deferred findings this run takes. --mode FIX: the audit run "
                        "whose queue holds the finding")
    p.add_argument("--finding", default="",
                   help="--mode FIX only: the queued finding this run fixes, the next "
                        "one `pipeline queue` names")
    p.add_argument("--no-fix", action="store_true")
    p.add_argument("--no-pr", action="store_true",
                   help="keep every fix of this audit a local commit: push nothing")
    p.add_argument("--run-id", default="")
    p.add_argument("--root", default=".")
    p.add_argument("--client", choices=["claude", "codex", "opencode"], default=None)
    p.add_argument("--auditor", action="append", default=[],
                   help="Codex DIFF/HUNT: each L1 dispatch role, once per scope")
    p.add_argument("--pyright-file", action="append", default=[], metavar="PATH",
                   help="DIFF only: preview added diagnostics in this Python audit path")
    p.add_argument("--profile", default="full", choices=list(pipeline_state.PROFILES),
                   help="bugs: L1 runs only code, bug (with STAKES and DAT), security "
                        "and env auditors")


def _add_dispatch(plsub) -> None:
    p = plsub.add_parser("check-dispatch", help="check a Codex L1 prompt before dispatch")
    p.add_argument("--role", required=True)
    p.add_argument("--prompt-file", required=True)
    p.add_argument("--root", default=".")


def _add_record(plsub) -> None:
    p = plsub.add_parser(
        "record", help="record that a layer was reached and judged"
    )
    p.add_argument("layer", choices=list(pipeline_state.LAYERS))
    p.add_argument("--status", default="done",
                   choices=["done", "skipped", "failed", "n/a"])
    # Free text, and load-bearing for L6: the gate reads this as the architect
    # verdict, so an empty --detail on L6 is itself a refusal rather than a pass.
    p.add_argument("--detail", default="")
    p.add_argument("--fixes", type=int, default=None,
                   help="number of fixes written to the tree (record at L4)")
    for flag, help_text in (
        ("--unique", "L2: unique findings after consolidation"),
        ("--confirmed", "L2.5: CONFIRMED verdicts"),
        ("--fp", "L2.5: FALSE_POSITIVE verdicts"),
        ("--uncertain", "L2.5: UNCERTAIN verdicts"),
        ("--duplicate", "L2.5: DUPLICATE verdicts"),
        ("--unverified", "L2.5: findings passed on without a verdict (P3; P2 on FAST and LITE), "
                         "each marked DEFERRED in the L2.5 file"),
        ("--stale", "L2.5, DEFERRED run only: findings whose code moved on (STALE)"),
        ("--prior-fp", "L2.5: findings the PRIOR_FP matcher suppressed (bugs match-fp)"),
        ("--to-fix", "L3: findings this run fixes itself (a deferred run's P3; LITE)"),
        ("--queue", "L3: P1 and P2 findings, each fixed in a run of its own"),
        ("--deferred", "L3: confirmed findings deferred, not fixed"),
    ):
        p.add_argument(flag, type=int, default=None, help=help_text)
    p.add_argument(
        "--output", default=None,
        help="L1, L2, L2.5, L3, L4: a JSON file holding the layer's work; it is copied "
             "into .claude/audits/runs/<run_id>/ so a paused run can resume from it. L6: "
             "the architect's ACCEPT or REJECT per false positive (required for APPROVED "
             "when L2.5 has any)",
    )
    p.add_argument("--root", default=".")

    p.add_argument(
        "--test-cmd", action="append", default=[], metavar="CMD",
        help="L5 of a FIX or DEFERRED run: a test command it ran, once per command; run again on "
             "the merge with the other open fixes. One program with its arguments, no shell")

    p.add_argument("--pyright-advisory", action="store_true",
                   help="L5: record new Python diagnostics for the fix, advisory only")


def _add_checkpoint(plsub) -> None:
    p = plsub.add_parser("checkpoint", help="save one L2.5 finding check")
    p.add_argument("finding_id")
    checkpoint_action = p.add_mutually_exclusive_group(required=True)
    checkpoint_action.add_argument("--begin", action="store_true", help="record dispatch intent")
    checkpoint_action.add_argument("--blocked", metavar="REASON", help="record an observed block")
    checkpoint_action.add_argument("--output", metavar="FILE", help="save one L2.5 verdict object")
    p.add_argument("--root", default=".")


def _add_status(plsub) -> None:
    p = plsub.add_parser("status", help="print the open run and what it still owes")
    p.add_argument(
        "--require-complete", action="store_true",
        help="exit 2 while the open run still owes a layer (Codex has no Stop hook)",
    )
    p.add_argument("--root", default=".")


def _add_pause(plsub) -> None:
    p = plsub.add_parser(
        "pause", help="pause after saving a layer or finding checkpoint"
    )
    p.add_argument("--reason", required=True)
    p.add_argument("--root", default=".")


def _add_resume(plsub) -> None:
    p = plsub.add_parser(
        "resume", help="resume a paused run; prints the next layer and its output files"
    )
    p.add_argument("--root", default=".")


def _add_abort(plsub) -> None:
    p = plsub.add_parser(
        "abort", help="close a run without satisfying its gates, on the record"
    )
    p.add_argument("--reason", required=True)
    p.add_argument("--root", default=".")


def _add_close(plsub) -> None:
    p = plsub.add_parser("close", help="retire a run that passed its gates")
    p.add_argument("--root", default=".")


def _add_end(plsub) -> None:
    p = plsub.add_parser(
        "end-fix", help="end a FIX run without a fix: parked at the cap, blocked by the "
                        "architect, or dropped by the new verdict; then revert and close"
    )
    p.add_argument("--as", dest="kind", required=True, choices=list(fix_runs.ENDS))
    p.add_argument("--reason", required=True)
    p.add_argument("--root", default=".")


def _add_queue(plsub) -> None:
    p = plsub.add_parser(
        "queue", help="the fix queue: with no action, every queue and the next command"
    )
    p.add_argument("--root", default=".")
    steps = p.add_subparsers(dest="step")
    for name, about in _QUEUE_STEPS.items():
        step = steps.add_parser(name, help=about)
        if name in ("check", "opened", "hold", "update", "skip"):
            step.add_argument("finding")
        if name in ("hold", "skip", "pause", "stop"):
            step.add_argument("--reason", required=True)
        if name != "refresh":
            step.add_argument("--run", default="",
                              help="the audit run whose queue is meant, when two could be")
        if name == "check":
            step.add_argument("--tests-unavailable", default="", metavar="WHY",
                              help="merge without running the tests, which cannot run here")
        if name == "refresh":
            step.add_argument("--no-pr", action="store_true",
                              help="publish nothing more for these queues")
        if name == "opened":
            step.add_argument("--pr", type=int, required=True)
        # The value given before the action holds unless it is given again after it.
        step.add_argument("--root", default=argparse.SUPPRESS)


def _add_deferred(plsub) -> None:
    p = plsub.add_parser(
        "deferred", help="after a run closes: what it deferred, and whether a second pass "
                         "over it is offered (RUN or SKIP, with reasons)"
    )
    p.add_argument("--run", default="",
                   help="a completed run id; default the newest completed run")
    p.add_argument("--write", default=None,
                   help="write the pool's findings to this file under "
                        ".claude/audits/out/, as a deferred run's L1 input")
    p.add_argument("--root", default=".")


def add_parser(sub) -> None:
    """Register `pipeline` and its subcommands on the top-level subparsers."""
    pl = sub.add_parser("pipeline", help="record and enforce /audit-fix layer progress")
    plsub = pl.add_subparsers(dest="pipeline_cmd", required=True)

    # The order is the order `--help` lists them in.
    for add in (_add_start, _add_dispatch, _add_record, _add_checkpoint, _add_status, _add_pause,
                _add_resume, _add_abort, _add_close, _add_end, _add_queue, _add_deferred):
        add(plsub)


def _stale_copy_warnings(root) -> list[str]:
    """Installed pipeline files that differ from this package's; never a refusal."""
    try:
        from .plugin import stale_copies
        return stale_copies(root)
    except Exception as exc:  # noqa: BLE001 (a warning about warnings must not stop a run)
        return [f"could not compare the installed pipeline files with the package ({exc})"]


def _refused(what: str, exc: Exception) -> int:
    print(json.dumps({"refused": what, "reason": str(exc)}), file=sys.stderr)
    return 2


def _start(a) -> int:
    try:
        if not a.tier and a.mode != "FIX":
            raise pipeline_state.RecordRefused(
                "--tier is required; only a FIX run takes its audit run's")
        if a.pyright_file and a.mode != "DIFF":
            raise pipeline_state.RecordRefused("--pyright-file is only for DIFF runs")
        state = run_start.start(
            a.tier, a.mode, no_fix=a.no_fix, run_id=a.run_id, base=a.base,
            parent=a.parent, root=a.root, client=a.client, auditors=a.auditor,
            profile=a.profile, no_pr=a.no_pr, finding=a.finding,
        )
    except pipeline_state.RecordRefused as exc:
        return _refused("start", exc)
    warnings = _stale_copy_warnings(a.root)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    started = {"started": state.to_json(), "warnings": warnings}
    if a.pyright_file:
        from . import pyright_pilot

        paths = [path.replace("\\", "/").removeprefix("./") for path in a.pyright_file]
        started["pyright_discovery"] = pyright_pilot.record(
            state, a.root, "discovery", state.base_commit, state.base_tree, paths,
        )
    print(json.dumps(started))
    return 0


def _check_dispatch(a) -> int:
    from . import dispatch_receipts
    try:
        receipt = dispatch_receipts.check(a.role, a.prompt_file, a.root)
    except ValueError as exc:
        return _refused("check-dispatch", exc)
    print(json.dumps({"checked_dispatch": receipt}))
    return 0


def _record(a) -> int:
    counts = {"unique": a.unique, "confirmed": a.confirmed, "fp": a.fp,
              "uncertain": a.uncertain, "duplicate": a.duplicate,
              "unverified": a.unverified, "stale": a.stale,
              "prior_fp": a.prior_fp, "to_fix": a.to_fix, "queue": a.queue,
              "deferred": a.deferred}
    # Recording writes only under .claude/audits/, which the fingerprint
    # excludes, so the tree taken before it is the tree after it.
    run_state = pipeline_state.load(a.root)
    tree = pipeline_state.current_tree(run_state, a.root) if run_state else None
    try:
        state = run_record.record(
            a.layer, status=a.status, detail=a.detail, fixes=a.fixes,
            counts=counts, output=a.output, root=a.root, tree=tree,
            test_cmds=a.test_cmd, pyright_advisory=a.pyright_advisory,
        )
    except pipeline_state.RecordRefused as exc:
        return _refused(a.layer, exc)
    decision = pipeline_state.verify_commit_allowed(state, root=a.root, tree=tree)
    recorded = {
        "recorded": a.layer,
        "run_id": state.run_id,
        "output": state.layers[a.layer].get("output"),
        "commit_allowed": decision.allowed,
        "outstanding": decision.reasons if not decision.allowed else [],
    }
    if "pyright_advisory" in state.layers[a.layer]:
        recorded["pyright_advisory"] = state.layers[a.layer]["pyright_advisory"]
    print(json.dumps(recorded))
    return 0


def _checkpoint(a) -> int:
    try:
        entry = checkpoint_gate.checkpoint_finding(
            a.finding_id, blocked=a.blocked, output=a.output, root=a.root,
        )
    except pipeline_state.RecordRefused as exc:
        return _refused("checkpoint", exc)
    print(json.dumps({"finding_id": a.finding_id, **entry}))
    return 0


def _status(a) -> int:
    state = pipeline_state.load(a.root)
    tree = pipeline_state.current_tree(state, a.root) if state else None
    decision = pipeline_state.verify_commit_allowed(state, root=a.root, tree=tree)
    owed = pipeline_state.outstanding(state, a.root, tree=tree) if state else []
    if state is not None and state.paused:
        # A paused run cannot close until it is resumed, whatever else it owes.
        owed = ["the run is paused; run `python -m cca_checks pipeline resume` to "
                "continue it, or `pipeline abort --reason` to retire it", *owed]
    if a.require_complete and state is not None and not owed:
        # Nothing is missing, but the run is still open: the Stop hook and the
        # commit guard keep treating it as in flight until it is retired.
        owed = ["every layer is recorded but the run is still open: run "
                "`python -m cca_checks pipeline close` to retire it"]
    required = pipeline_state.required_layers(state, a.root, tree=tree) if state else []
    print(json.dumps({
        "open": state is not None,
        "run": state.to_json() if state else None,
        "paused": state.paused if state else None,
        "checkpoints": pipeline_state.finding_checkpoints(state, tree) if state else {},
        "required": list(required),
        "commit_allowed": decision.allowed,
        "outstanding": decision.reasons if not decision.allowed else [],
        "outstanding_to_close": owed,
    }))
    return 2 if (a.require_complete and owed) else 0


def _pause(a) -> int:
    try:
        state = run_pause.pause(a.reason, root=a.root)
    except pipeline_state.RecordRefused as exc:
        return _refused("pause", exc)
    print(json.dumps({"paused": state.run_id, **(state.paused or {})}))
    return 0


def _resume(a) -> int:
    try:
        result = run_pause.resume(root=a.root)
    except pipeline_state.RecordRefused as exc:
        return _refused("resume", exc)
    print(json.dumps(result))
    return 0


def _deferred(a) -> int:
    try:
        if a.write is not None:
            offer, path = deferred_offer.write_deferred(a.write, a.run, root=a.root)
            print(json.dumps({**offer.to_json(), "written": path}))
            return 0
        offer = deferred_offer.deferred_report(a.run, root=a.root)
    except pipeline_state.RecordRefused as exc:
        return _refused("deferred", exc)
    print(json.dumps(offer.to_json()))
    return 0


def _queue(a) -> int:
    try:
        result = _queue_step(a)
    except (ValueError, GhError) as exc:
        return _refused(f"queue {a.step or ''}".strip(), exc)
    print(json.dumps(result))
    return 0


def _end_fix(a) -> int:
    try:
        state = fix_runs.end(a.kind, a.reason, root=a.root)
    except pipeline_state.RecordRefused as exc:
        return _refused("end-fix", exc)
    print(json.dumps({"ended": state.run_id, "finding": state.finding, **(state.ended or {})}))
    return 0


def _abort(a) -> int:
    log = run_close.abort(a.reason, root=a.root)
    print(json.dumps({"aborted": log is not None, "logged_to": str(log) if log else None}))
    return 0


def _close(a) -> int:
    try:
        log = run_close.close(root=a.root)
    except pipeline_state.RecordRefused as exc:
        return _refused("close", exc)
    print(json.dumps({"closed": log is not None, "logged_to": str(log) if log else None}))
    return 0


_COMMANDS = {
    "start": _start, "check-dispatch": _check_dispatch, "record": _record,
    "checkpoint": _checkpoint, "status": _status, "pause": _pause, "resume": _resume,
    "deferred": _deferred, "queue": _queue, "end-fix": _end_fix, "abort": _abort,
    "close": _close,
}


def run(a) -> int:
    """Run the `pipeline` subcommand. Prints JSON; returns a process exit code.

    Every path prints an object rather than a line of prose, because the caller
    is usually an orchestrator reading the result back, and a status a model has
    to parse out of English is a status it will eventually parse wrong.

    `record` and `status` fingerprint the tree once and judge everything against
    that one value: each fingerprint is a `git add -A` over the whole repository.
    """
    try:
        return _COMMANDS[a.pipeline_cmd](a)
    except ValueError as exc:
        # A bad tier, an unknown layer, or an unparseable state file. Exit
        # non-zero so a shell chain stops here: a recording step that silently
        # failed would leave the run looking less complete than it is, or more.
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
