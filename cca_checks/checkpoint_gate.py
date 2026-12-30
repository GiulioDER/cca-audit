"""Finding checkpoints: checks saved one at a time once L2 is recorded, and their gate at L2.5."""

from __future__ import annotations

import json
import pathlib

from . import layer_outputs, run_pause
from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core


def _deferrable(tier: str, finding: dict) -> bool:
    """Whether L2.5 may pass `finding` on unverified on a run of `tier`."""
    if finding["priority"] == "P1":
        return False
    if tier in core.LIGHT_TIERS:
        return True
    return (finding["priority"] == "P3"
            and finding.get("defect_class") in layer_outputs.DEFERRABLE_P3_CLASSES)


def checkpoint_finding(finding_id: str, *, blocked: str | None = None, output=None,
                       root: str | pathlib.Path = ".") -> dict:
    """Save an in-flight check, a platform block, or the final L2.5 verdict row; after L2.5 too,
    since it may be recorded again."""
    state = ps.load(root)
    if state is None or state.legacy or "L2" not in state.layers:
        raise RecordRefused("finding checkpoints need an open run that recorded L2, started by "
                            "cca_checks 0.11 or later")
    if state.paused:
        raise RecordRefused(ps._PAUSED)
    try:
        if finding_id not in {row["id"] for row in ps._stored_l2(state, root)}:
            raise RecordRefused(f"{finding_id} was not recorded at L2")
    except layer_outputs.ShapeError as exc:
        raise RecordRefused(str(exc)) from exc

    tree = ps.current_tree(state, root)
    if tree is None:
        raise RecordRefused("the working tree could not be fingerprinted")
    entry = {"state": "in_progress", "tree": tree, "l2_seq": state.layers["L2"]["seq"]}
    if blocked is not None:
        reason = " ".join(blocked.split())
        if not reason:
            raise RecordRefused("a blocked checkpoint needs the observed reason")
        entry.update(state="blocked", reason=reason)
    if output is not None:
        previous = ps.finding_checkpoints(state, tree).get(finding_id)
        if previous is not None and not previous["current"]:
            raise RecordRefused(f"{finding_id} checkpoint is stale; begin a fresh check")
        result = json.loads(ps._read_output("L2.5", output, root))
        verdict = result.get("verdict") if isinstance(result, dict) else None
        if not isinstance(verdict, str) or verdict not in layer_outputs.COUNT_OF:
            raise RecordRefused("a completed checkpoint needs one L2.5 verdict object")
        if result.get("id") != finding_id:
            raise RecordRefused(f"the verdict object must name {finding_id}")
        entry.update(state="complete", result=result)
    state.checkpoints[finding_id] = entry
    ps._write(state, root)
    return entry


def _check_checkpoint_gate(state: PipelineState, tree: str | None, root) -> None:
    if not state.checkpoints:
        return
    findings = {row["id"]: row for row in ps._stored_l2(state, root)}
    checkpoints = ps.finding_checkpoints(state, tree)
    waiting = [
        finding_id for finding_id, entry in checkpoints.items()
        if finding_id in findings
        and (not entry["current"] or entry["state"] != "complete")
        and not (
            entry["current"] and entry["state"] == "blocked" and state.mode != "DEFERRED"
            and _deferrable(state.tier, findings[finding_id])
        )
    ]
    if waiting:
        reason = (f"L2.5 is waiting for finding checkpoints: {', '.join(waiting)}. A stale one "
                  "needs a fresh check: `python -m cca_checks pipeline checkpoint <id> --begin`, "
                  "after `python -m cca_checks pipeline resume` if the run is paused")
        if "L2.5" not in state.layers:
            run_pause._pause(state, reason, tree, root)
        raise RecordRefused(reason)


def _check_checkpoint_results(state: PipelineState, value: list) -> None:
    results = {row["id"]: row for row in value}
    for finding_id, entry in state.checkpoints.items():
        row = results.get(finding_id)
        if row is None:
            continue
        if entry["state"] == "complete" and row != entry["result"]:
            raise RecordRefused(f"L2.5 changes the checkpointed verdict row for {finding_id}")
        if entry["state"] == "blocked" and row["verdict"] != "DEFERRED":
            raise RecordRefused(f"L2.5 must report blocked {finding_id} as DEFERRED")
