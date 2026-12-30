"""Which proofs the open run still owes before L5.6 may be recorded.

`plugin/tools/cca_tautology_check.py` runs the proofs, then asks here what the run's stored
layers, ledger and tree say must have one. It is in the package and not beside the tool because
every question needs an open run, which only the package can read. Each function reads the run of
the current directory, and nothing is owed when none is open.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from . import fixaudit, fixaudit_record, layer_outputs, pipeline_state, plan_answer


class Proof(Protocol):
    """What is read of a proof's result, the tool's `ProofResult`."""

    finding: str

    @property
    def is_proof(self) -> bool: ...


def planned_p1() -> int:
    """CONFIRMED P1 ledger rows of the open run that need a proof, when it fixed anything.

    `--no-proofs` claims no P1 needs a proof. The ledger (Step 2.5b) records each
    verdict's canonical priority, so the claim is checked rather than taken on trust,
    whenever the run fixed anything: L3 planned fixes, L4 recorded some, or the tree
    moved off its base. The rows are written before any fix id exists, so they cannot
    say which P1 is still being fixed; a P1 parked at the attempt cap is declared with
    `--parked`, bounded by this count and written into L5.6 for the architect, who
    checks it against FIX_JOURNAL. Nothing stored names which fixes a gate parked after
    L4, so a tighter bound waits on pinned L3/L4 output shapes (U16).
    Raises ValueError for an unreadable run state, and for a ledger (on STANDARD or DEEP)
    holding fewer CONFIRMED rows for the run than L2.5 confirmed (missing, emptied or
    rewritten).
    """
    state = pipeline_state.load(".")
    if state is None:
        return 0
    plan = state.layers.get("L3") or {}
    to_fix = int((plan.get("counts") or {}).get("to_fix") or 0)
    edited = (state.fixes_applied > 0
              or pipeline_state.current_tree(state, ".") != state.base_tree)
    if to_fix <= 0 and not edited:
        return 0
    verified = state.layers.get("L2.5") or {}
    confirmed = int((verified.get("counts") or {}).get("confirmed") or 0)
    rows, _ = pipeline_state.ledger_rows(".")
    # A fix run whose verdict was carried over has no ledger row: its audit run holds it.
    carried = verified.get("source") == "carried"
    owner = state.parent if carried else state.run_id
    mine = [row for row in rows if str(row.get("run_id")) == owner
            and "verdict" in row and str(row.get("verdict")) == "CONFIRMED"]
    if state.tier not in pipeline_state.core.LIGHT_TIERS and len(mine) < confirmed:
        # L2.5 checked these rows against its counts, so fewer now means the ledger was
        # lost, emptied or rewritten; an absence of rows is not an absence of P1s.
        raise ValueError(
            f"the disposition ledger {pipeline_state.LEDGER} holds {len(mine)} CONFIRMED "
            f"row(s) for run {owner} but L2.5 confirmed {confirmed}; the zero-proof "
            "claim cannot be checked"
        )
    if carried:
        mine = [row for row in mine if row.get("finding_id") == state.finding]
    # A queued finding is fixed, and proved, in a run of its own; one L4 declares parked is not.
    stored_plan = pipeline_state._stored_json(state, "L3", ".")
    queued = stored_plan.get("queue", []) if isinstance(stored_plan, dict) else []
    not_here = {*queued, *plan_answer.declared(state, ".")}
    mine = [row for row in mine if row.get("finding_id") not in not_here]
    by_ledger = sum(1 for row in mine if str(row.get("priority", "")).upper() == "P1")
    # The ledger's priority is written by hand and record L2.5 does not check it against L2,
    # so the run's own stored L2 and L2.5 are counted too, and the larger count holds.
    l2 = pipeline_state._stored_l2(state, ".")
    l25 = pipeline_state._stored_l25(state, ".", [r["id"] for r in l2])
    stored = sum(1 for r in l2 if r["priority"] == "P1" and l25.get(r["id"]) == "CONFIRMED"
                 and r["id"] not in not_here)
    return max(by_ledger, stored)


def owed_fix_audit_proofs() -> list[str]:
    """The open run's fix audit rows whose repair is still in the tree and needs a proof
    (`fixaudit_record.owed_proofs`). Raises ValueError for an unreadable run state or kept pass,
    and for a fix audit report that cannot be built."""
    state = pipeline_state.load(".")
    if state is None:
        return []
    return fixaudit_record.owed_proofs(Path("."), state)


def lite_unproven(results: Sequence[Proof]) -> list[str]:
    """The findings a LITE run planned to fix that no RED proof covers, by finding or fix id.

    A LITE run has no architect to find an orphan fix, so the tool refuses one: every finding
    in L3's `to_fix`, P2 included, needs a RED proof, unless L4 declares it parked. Empty on
    every other tier.
    """
    state = pipeline_state.load(".")
    if state is None or state.tier != "LITE":
        return []
    plan = pipeline_state._stored_json(state, "L3", ".")
    parked = plan_answer.declared(state, ".")
    planned = [i for i in (plan.get("to_fix", []) if isinstance(plan, dict) else [])
               if i not in parked]
    stored = pipeline_state._stored_json(state, "L4", ".")
    fixes = layer_outputs.l4_fixes(stored) if stored is not None else []
    proved = {r.finding.upper() for r in results if r.is_proof}
    covered = proved | {str(f["finding"]).upper() for f in fixes
                        if str(f.get("fix_id")).upper() in proved}
    return [finding for finding in planned if str(finding).upper() not in covered]


def code_unproven(results: Sequence[Proof],
                  parked: list[str]) -> tuple[list[str], list[str]]:
    """The fixes of a STANDARD or DEEP run that change code and that no proof in `results` names,
    and the `parked` fixes as L5.6 names them for the architect.

    A finding's priority says how bad the defect was, not whether its fix can break something:
    in a DEEP run of 2026-12-14 every finding was P3, so no fix owed a proof, and a fix that
    rewrote a string clip reached the architect untested and wrong. So every fix still in the
    tree that changes more than comments, docstrings or prose (`fixaudit.code_fixes`) needs one,
    whatever its priority. A fix that cannot fail before it lands, a refactor meant to change no
    behaviour, is parked. A claimed proof that is not RED is left to the tool, which
    records L5.6 failed.

    A parked fix stays in L4, so in a file a live fix also changed it still looks unproven. It is
    excused only when every code file it lists that changed belongs to a fix proved RED, so no
    changed file goes unproved; whose hunks a shared file holds is the architect's to check.
    Raises ValueError when the run's fixes cannot be read or a parked fix is not excused.
    """
    state = pipeline_state.load(".")
    if state is None or state.tier not in ("STANDARD", "DEEP"):
        if parked:
            raise ValueError("--parked-fix needs an open STANDARD or DEEP run")
        return [], []
    tree = pipeline_state.current_tree(state, ".")
    if tree is None:
        raise ValueError("the working tree could not be fingerprinted, so the fixes that change "
                         "code cannot be found")
    if not parked and (tree == state.prefix_tree or "L4" not in state.layers):
        return [], []
    listed = {str(f["fix_id"]).upper(): f for f in fixaudit.stored_fixes(Path("."), state)}
    claimed = {r.finding.upper() for r in results}
    held = {fix_id.upper() for fix_id in parked}
    for fix_id in sorted(held):
        if fix_id not in listed:
            raise ValueError(f"--parked-fix: L4 lists no fix {fix_id}")
        if fix_id in claimed:
            raise ValueError(f"--parked-fix: {fix_id} is both parked and proved")
    fixes = fixaudit.code_fixes(Path("."), state, tree)
    live = [f for f in fixes if str(f["fix_id"]).upper() not in held]

    def named(fix: dict, ids: set[str]) -> bool:
        return bool({str(fix["fix_id"]).upper(), str(fix["finding"]).upper()} & ids)

    red = {r.finding.upper() for r in results if r.is_proof}
    proved = {path for f in live if named(f, red) for path in f["code_files"]}
    for f in fixes:
        left = sorted(set(f["code_files"]) - proved)
        if str(f["fix_id"]).upper() in held and left:
            raise ValueError(f"--parked-fix: {f['fix_id']} is still in the tree "
                             f"({', '.join(left)}), and no fix proved RED lists that change; "
                             "revert it whole")
    return ([f["fix_id"] for f in live if not named(f, claimed)],
            [f"{listed[i]['fix_id']} ({listed[i]['finding']})" for i in sorted(held)])
