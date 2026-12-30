"""How a run's L4 answers the plan of its L3: each planned finding is fixed or declared parked.

`record L4` refuses a file that leaves a planned finding out. `pipeline close` and the red-state
proof read the declarations back, so a finding that was not fixed is never lost or counted as fixed.
"""

from __future__ import annotations

from . import layer_outputs
from . import pipeline_state as ps
from .layer_outputs import ShapeError
from .pipeline_state import PipelineState

#: The reason of a planned finding that an L4 recorded by an older version says nothing of.
NO_REASON = "L4 left it out and gave no reason"


def planned(state: PipelineState, root) -> list[str]:
    """The findings this run was to fix; ShapeError when L3 planned some and its file is lost."""
    if state.mode == "FIX":
        return [str(state.finding)]
    count = ps._layer_count(state, "L3", "to_fix") or 0
    if not count:
        return []
    plan = ps._stored_json(state, "L3", root)
    ids = plan.get("to_fix") if isinstance(plan, dict) else None
    if not isinstance(ids, list) or len(ids) != count or not all(isinstance(i, str) for i in ids):
        raise ShapeError("L3's stored plan is missing or is not the one it recorded")
    return ids


def _stored_fixes(state: PipelineState, root) -> dict[str, str]:
    """Finding to fix id, from the L4 this run holds; empty without a readable one."""
    try:
        fixes = layer_outputs.l4_fixes(ps._stored_json(state, "L4", root))
    except ShapeError:
        return {}
    return {f["finding"]: str(f.get("fix_id")) for f in fixes}


def _to_answer(state: PipelineState, verdicts: dict[str, str], root) -> list[str]:
    """The planned findings L2.5 still confirms: a new verdict may have settled one since L3."""
    try:
        return [i for i in planned(state, root) if verdicts.get(i) == "CONFIRMED"]
    except ShapeError as exc:
        raise ShapeError(
            f"L4 cannot be recorded: {exc}. Record L3 again with the same plan, then L4; if that "
            "is refused, undo this run's edits and only those, the files it added included, then "
            'end the run with `python -m cca_checks pipeline abort --reason "<why>"` and start '
            "again"
        ) from exc


def check(state: PipelineState, value, fixes: list[dict], verdicts: dict[str, str], root) -> None:
    """Refuse an L4 file, `value`, that does not answer the plan; `fixes` are its entries.

    Outside LITE an entry stays once an L4 of this run listed it, reverted or not: the fix audit
    reads the revert from it. A LITE run needs a RED proof for each entry, so there a fix that
    failed is declared instead.
    """
    declared_now = layer_outputs.l4_parked(value)
    if state.mode == "FIX" and declared_now:
        raise ShapeError('a fix run declares nothing parked; remove "parked" from L4\'s file')
    fixed = {f["finding"] for f in fixes}
    to_answer = _to_answer(state, verdicts, root)
    held = {} if state.tier == "LITE" else _stored_fixes(state, root)
    dropped = [f"{i} ({held[i]})" for i in to_answer if i in held and i not in fixed]
    if dropped:
        raise ShapeError(
            f"L4 no longer lists the fix of {', '.join(dropped)}, which the L4 recorded before it "
            "lists; put the entry back with the same fix_id and files, even when its edits were "
            'reverted, and name the finding in "fixes" only')
    extra = [i for i in declared_now if i not in to_answer]
    if extra:
        raise ShapeError(f"L4 declares {', '.join(extra)} parked, which this run does not plan to "
                         'fix; remove it from "parked"')
    both = [i for i in declared_now if i in fixed]
    if both:
        raise ShapeError(f'L4 names {", ".join(both)} in both "fixes" and "parked"; remove it '
                         'from "parked", or remove its entry from "fixes" if this run holds no fix '
                         'of it')
    left = [i for i in to_answer if i not in fixed and i not in declared_now]
    if left and state.mode == "FIX":
        raise ShapeError(
            f"L4 leaves out {left[0]}, the finding this run fixes; make its fix and list it, or "
            "undo this run's edits, end the run with `python -m cca_checks pipeline end-fix "
            '--as blocked --reason "<why>"` and close it')
    if left:
        raise ShapeError(
            f"L4 leaves out {', '.join(left)}, which L3 planned to fix in this run. Make the fix "
            "and list it, or undo the edits made for it, its test included, and declare it: "
            '{"fixes": [...], "parked": [{"finding": "<id>", "reason": "<why it is not fixed>"}]}')


def declared(state: PipelineState, root) -> dict[str, str]:
    """The planned findings the stored L4 declares parked, each with its reason.

    An L4 stored by an older version may hold a `parked` of another shape, which declares nothing.
    """
    try:
        said = layer_outputs.l4_parked(ps._stored_json(state, "L4", root))
        fixed = _stored_fixes(state, root)
        return {i: said[i] for i in planned(state, root) if i in said and i not in fixed}
    except ShapeError:
        return {}


def unfixed(state: PipelineState, root) -> dict[str, str]:
    """At close, each planned finding the stored L4 lists no fix for, with its reason.

    ShapeError when the plan or the L4 is lost, since either would hide such a finding. A fix run
    has none: its queue says how it ended. Nor has a run opened with `--no-fix`, which owes no L4
    and leaves every CONFIRMED finding in its pool.
    """
    ids = [] if state.mode == "FIX" or state.no_fix else planned(state, root)
    if not ids:
        return {}
    try:
        fixes = layer_outputs.l4_fixes(ps._stored_json(state, "L4", root))
    except ShapeError as exc:
        raise ShapeError("L4's stored file is missing or unreadable") from exc
    fixed, said = {f["finding"] for f in fixes}, declared(state, root)
    return {i: said.get(i, NO_REASON) for i in ids if i not in fixed}
