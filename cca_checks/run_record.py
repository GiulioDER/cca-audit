"""Recording a layer: the order of its checks, then what it leaves on disk and in the state.

What each layer must agree with is in `layer_checks`, `false_positives` and `run_brief`.
"""

from __future__ import annotations

import json
import pathlib
import re

from . import (
    checkpoint_gate,
    dispatch_receipts,
    false_positives,
    fix_runs,
    layer_checks,
    layer_outputs,
    run_brief,
)
from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core

#: How many changed files a refusal names.
NAMED_PATHS = 20

#: A full git object id, SHA-1 or SHA-256, which git cannot read as an option.
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _open_state(layer: str, root) -> PipelineState:
    """The open, unpaused run that `layer` is recorded in."""
    if layer not in ps.LAYERS:
        raise ValueError(f"unknown layer {layer!r} (expected one of {', '.join(ps.LAYERS)})")
    state = ps.load(root)
    if state is None:
        raise ValueError(
            "no CCA run is open; run `python -m cca_checks pipeline start --tier <TIER>` "
            "at Step 0.6 (Step 0.4 for a hunt) before recording a layer"
        )
    if state.paused:
        raise RecordRefused(ps._PAUSED)
    return state


def _refuse_arguments(layer: str, state: PipelineState, output, test_cmds: list[str] | None,
                      pyright_advisory: bool) -> None:
    """Refuse a layer this run does not record, and an argument `layer` does not take."""
    if state.mode == "FIX" and layer in fix_runs.CARRIED:
        raise RecordRefused(
            f"{layer} of a FIX run is carried over from audit run {state.parent}; it is not "
            "recorded again"
        )
    if state.ended:
        raise RecordRefused(
            f"this fix run ended without a fix ({state.ended['as']}); revert what is left of it "
            "and close the run"
        )
    if test_cmds and layer != "L5":
        raise RecordRefused(f"--test-cmd is what L5 ran; it is refused with {layer}")
    if pyright_advisory and layer != "L5":
        raise RecordRefused(f"--pyright-advisory records L5 evidence; it is refused with {layer}")
    if output is not None and layer not in ps.OUTPUT_LAYERS and layer != "L6":
        raise RecordRefused(
            f"{layer} does not take --output; only {', '.join(ps.OUTPUT_LAYERS)} and L6 store "
            "their work on disk"
        )


def _refuse_early_edits(layer: str, state: PipelineState, tree: str | None, root) -> None:
    """Refuse `layer` unless the tree is the one the run started from.

    An early fix would be judged as if it were the code with the bug, and be part of the tree every
    fix is measured from, where the fix audit does not see it.
    Only a run that starts from committed work can be held to this: the user may go on working
    while a diff is audited, and a LITE run may start over uncommitted work.
    """
    base = state.base_tree
    if tree is not None and tree == base:
        return
    again = ('end the run with `python -m cca_checks pipeline abort --reason "<why>"` and start '
             "again (a fix run with `/audit-fix continue`)")
    done = None
    if tree and isinstance(base, str) and _OBJECT_ID.fullmatch(base):
        done = ps._git(root, "diff", "--name-only", "--no-renames", "--no-relative",
                       "--ignore-submodules=none", "-z", base, tree)
    if done is None or done.returncode != 0:
        raise RecordRefused(
            f"{layer} cannot be recorded: the working tree could not be compared with the one this "
            "run started from (git missing from PATH, older than 2.31, or timed out, now or at the "
            "start), so a fix made too early would not be seen. Fix git and record again; if that "
            f"is refused too, undo this run's edits, {again}"
        )
    paths = [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]
    more = f" and {len(paths) - NAMED_PATHS} more" if len(paths) > NAMED_PATHS else ""
    why, then = ("it judges the code the fixes start from", again) if layer == "L2.5" else (
        "a fix made before the plan would not be measured",
        "record L3 again and make the fixes after it. If a change the user committed or pulled "
        f"stays on this branch, {again} instead")
    raise RecordRefused(
        f"{layer} cannot be recorded: {', '.join(paths[:NAMED_PATHS])}{more} changed since this "
        f"run started, and {why}. Undo this run's own edits to them by hand, and unstage those it "
        "staged. Never undo a change that is not this run's, nor restore a whole file that holds "
        "one: ask the user to set it aside, for example in a commit on another branch. "
        f"Then {then}"
    )


def _check_order(layer: str, state: PipelineState, fixes: int | None, tree: str | None,
                 root) -> None:
    """Refuse `layer` before the layers it follows, and a verdict no fingerprint can hold."""
    raw = state.to_json()
    owed = core.fixes_owed(raw, tree) or (fixes or 0) > 0
    missing = [p for p in core.predecessors(layer, raw, owed) if p not in state.layers]
    if missing:
        raise RecordRefused(
            f"{layer} cannot be recorded before {', '.join(missing)}; re-read "
            f"{core.HEADINGS[missing[0]]} of audit-fix.md and run it first"
        )
    if (layer == "L2.5" and state.mode == "FIX") or (
            layer in ("L2.5", "L3") and state.mode == "DEFERRED" and state.prefix_tree is None):
        _refuse_early_edits(layer, state, tree, root)
    if layer in core.FIX_VERDICT_LAYERS and tree is None:
        raise RecordRefused(
            f"{layer} cannot be recorded: the working tree could not be fingerprinted "
            "(git missing from PATH, older than 2.31, or timed out), so the verdict "
            "could never be shown current. Fix git and record again, or retire the run "
            "with `pipeline abort --reason`"
        )
    gate04 = state.layers.get("L0.4")
    if "L0.4" in core.predecessors(layer, raw, owed) and \
            str((gate04 or {}).get("detail", "")).strip().upper() != "PASS":
        raise RecordRefused(
            "L0.4 did not read PASS; a hunt that fails viability is aborted with "
            "`pipeline abort --reason`, never continued"
        )
    if layer == "L2.5":
        try:
            checkpoint_gate._check_checkpoint_gate(state, tree, root)
        except layer_outputs.ShapeError as exc:
            raise RecordRefused(str(exc)) from exc


def _checked_work(layer: str, state: PipelineState, counts: dict, detail: str, output,
                  tree: str | None, root) -> bytes | None:
    """The bytes of the layer's work file, once it agrees with the run; None without one."""
    if layer in ps.OUTPUT_LAYERS:
        data = ps._read_output(layer, output, root)
        layer_checks._check_shape(layer, state, counts, data, root)
        if layer == "L1":
            run_brief._check_prior_brief(state, root)
            try:
                dispatch_receipts.require(state, root, tree)
            except ValueError as exc:
                raise RecordRefused(str(exc)) from exc
        return data
    if layer == "L6":
        # Optional: only an APPROVED verdict over false positives requires the file.
        data = ps._read_output(layer, output, root) if output is not None else None
        value = None if data is None else json.loads(data)
        false_positives._check_l6(state, detail, value, root)
        return data
    return None


def _enter_l3(state: PipelineState, counts: dict, tree: str | None, root) -> None:
    """Before the fixes: keep the tree they change, then check out the branch of the P3 commit.

    In this order, because keeping the tree refuses an L3 recorded again over the fixes, and a
    refusal must leave the checkout on the branch that holds them.
    """
    if state.fix_audit:
        ps._store_prefix_tree(state, tree, root)
    if counts.get("to_fix") and state.landing:
        fix_runs.enter_p3_branch(state.run_id, state.landing, root)


def _store_work(layer: str, state: PipelineState, entry: dict, data: bytes | None,
                fp_anchors: dict | None, root) -> None:
    """Copy the layer's work into the run's directory, before the state names it.

    `fp_anchors` is given for an L2.5 that owes the disposition ledger. The verdict rows it was
    checked against are kept too, with their digest in `entry`: `ps.outstanding` compares them.
    """
    if data is not None:
        entry["output"] = ps._store_output(state, layer, data, root)
    if fp_anchors is not None:
        ps._store_run_file(state, false_positives.FP_ANCHORS, fp_anchors, root)
        rows = ps._run_verdicts(root, state.run_id)
        ps._store_run_file(state, ps.L25_LEDGER, rows, root)
        entry["ledger"] = ps._ledger_digest(rows)
    if layer == "L2.5" and state.checkpoints:
        ps._store_run_file(state, "L2.5-checkpoints.json", state.checkpoints, root)


def record(layer: str, *, status: str = "done", detail: str = "", fixes: int | None = None,
           counts: dict | None = None, source: str = "cli", output=None,
           test_cmds: list[str] | None = None,
           pyright_advisory: bool = False,
           root: str | pathlib.Path = ".",
           tree: str | None | ps._Unset = ps._UNSET) -> PipelineState:
    """Record that `layer` was reached and given a verdict.

    Raises RecordRefused when the run is paused, the layer is out of order, is a tool
    layer recorded by hand, carries counts that do not agree with the run, or (schema 2)
    is one of OUTPUT_LAYERS without a readable JSON `output` file, or is an L2, L2.5, L3 or L4 file
    that disagrees with its counts or with the earlier files (see `_check_shape`). A layer outside
    OUTPUT_LAYERS given an `output` is refused too, so the prose cannot drift from the
    code by passing a flag that would be silently ignored.

    `test_cmds` are the commands L5 ran. A run whose commit is test-merged with others before it
    lands must name them (`fix_runs.test_commands`).

    `tree`, when passed, must be a fingerprint taken in this same call chain with
    nothing but `.claude/audits/` written since; omitted, it is computed here.
    """
    state = _open_state(layer, root)
    _refuse_arguments(layer, state, output, test_cmds, pyright_advisory)
    entry = {"status": status, "detail": detail, "at": core.now()}
    data = None
    fp_anchors: dict | None = None
    if not state.legacy:
        if layer in core.TOOL_LAYERS and source != "tool":
            raise RecordRefused(
                f"{layer} is recorded by its tool, not by hand: {core.TOOL_LAYERS[layer]}"
            )
        tree = ps._tree(state, root, tree)
        _check_order(layer, state, fixes, tree, root)
        counts = {k: v for k, v in (counts or {}).items() if v is not None}
        layer_checks._check_counts(layer, state, counts, root)
        data = _checked_work(layer, state, counts, detail, output, tree, root)
        if layer == "L5" and state.per_bug and state.mode in ("FIX", "DEFERRED"):
            entry["test_cmds"] = fix_runs.test_commands(test_cmds or [])
        if layer == "L3":
            _enter_l3(state, counts, tree, root)
        if layer == "L2.5" and state.tier not in core.LIGHT_TIERS:
            fp_anchors = false_positives._fp_anchors(state, root)
        if pyright_advisory:
            from . import pyright_pilot

            entry["pyright_advisory"] = pyright_pilot.record(
                state, root, "l5", state.prefix_tree, tree)
        state.seq += 1
        entry.update({"seq": state.seq, "source": source})
        if counts:
            entry["counts"] = counts
        if layer in core.FIX_VERDICT_LAYERS:
            entry["tree"] = tree
    if data is None and output is not None:
        # A 0.10.x run never requires the file, but one it is given is kept, not ignored.
        data = ps._read_output(layer, output, root)
    _store_work(layer, state, entry, data, fp_anchors, root)
    state.layers[layer] = entry
    if fixes is not None:
        state.fixes_applied = int(fixes)
    if state.mode == "FIX" and layer == "L2.5" and entry.get("counts", {}).get("confirmed"):
        fix_runs.carry_plan(state, tree if isinstance(tree, str) else None, root)
    ps._write(state, root)
    return state
