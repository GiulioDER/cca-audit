"""Pausing an open run between two records, and resuming it in a later session."""

from __future__ import annotations

import os
import pathlib

from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core


def pause(reason: str, root: str | pathlib.Path = ".") -> PipelineState:
    """Pause the open run between two records, so a later session can resume it.

    The state learns about a layer only when it is recorded, so it cannot see auditors
    or edits still in flight. A pause is therefore allowed between any two records, and
    the prose says to pause only right after a `record` returned; by then every recorded
    layer that owns work (OUTPUT_LAYERS) has that work on disk.
    """
    state = ps.load(root)
    if state is None:
        raise RecordRefused("no CCA run is open; there is nothing to pause")
    if state.legacy:
        raise RecordRefused(
            "this run was started by cca_checks 0.10.x, which cannot pause; finish it, or "
            "retire it with `pipeline abort --reason`"
        )
    if state.paused:
        raise RecordRefused(ps._PAUSED)
    _pause(state, reason, core.fingerprint(root), root)
    return state


def _pause(state: PipelineState, reason: str, tree: str | None, root) -> None:
    state.paused = {"at": core.now(), "reason": reason, "tree": tree}
    ps._write(state, root)
    core.append_log(root, f"| {state.paused['at']} | run {state.run_id} | PAUSED | {reason} |")


def resume(root: str | pathlib.Path = ".") -> dict:
    """Resume a paused run and say where it stands.

    Returns the run id; whether the tree changed while paused (an unknown fingerprint
    counts as changed); the first required layer still owed and its heading; every
    recorded layer's output file in pipeline order; and what the run still owes by the
    usual rules, so a verdict made stale by an edit made while paused is listed.
    """
    state = ps.load(root)
    if state is None:
        raise RecordRefused("no CCA run is open; there is nothing to resume")
    if not state.paused:
        raise RecordRefused("the run is not paused; there is nothing to resume")
    stored = state.paused.get("tree")
    tree = ps.current_tree(state, root)
    state.paused = None
    # A resumed session is a new session: it gets the Stop hook's three refusals again,
    # and it owns the run from here, so the stop guard holds it rather than the opener.
    state.stop_refusals = 0
    state.owner_session = os.environ.get("CLAUDE_CODE_SESSION_ID") or state.owner_session
    state.stop_logged = False
    raw = state.to_json()
    nxt = None if state.legacy else core.next_owed(raw, tree)
    result = {
        "resumed": state.run_id,
        "tree_changed": tree is None or stored is None or tree != stored,
        "next": nxt,
        "heading": core.HEADINGS[nxt] if nxt else None,
        "outputs": {
            layer: state.layers[layer]["output"] for layer in ps.LAYERS
            if isinstance(state.layers.get(layer), dict) and state.layers[layer].get("output")
        },
        "outstanding": [] if state.legacy else core.outstanding(raw, tree),
    }
    if state.checkpoints:
        result["checkpoints"] = ps.finding_checkpoints(state, tree)
    ps._write(state, root)
    changed = ", tree changed while paused" if result["tree_changed"] else ""
    core.append_log(
        root, f"| {core.now()} | run {state.run_id} | RESUMED | next {nxt or 'none'}{changed} |"
    )
    return result
