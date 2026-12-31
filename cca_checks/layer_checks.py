"""What a recorded layer must agree with: its counts, its work file and the earlier layers.

`run_record.record` calls `_check_counts` and then `_check_shape`. Both only read, but for the
tools that settle a LITE run's CONFIRMED findings again, so a refusal here leaves the run as it was.
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib

from . import checkpoint_gate, deferred, false_positives, layer_outputs, plan_answer, settle
from . import pipeline_state as ps
from .disposition_ledger import HOW_TO_CORRECT, finding_of
from .pipeline_state import PipelineState, RecordRefused, core

_NO_DEFERRAL = (
    "a DEFERRED or FIX run cannot defer: its findings are the ones left to it, so each is "
    "verified and "
    "then fixed, or left UNCERTAIN for a human"
)

_NO_FIX_PLAN = (
    "L3 is refused: this run was opened with `--no-fix`, so it plans no fix. The next step is "
    "`python -m cca_checks pipeline close`, which names anything that still keeps the run open. "
    "Once it is closed, every finding L2.5 left CONFIRMED or DEFERRED is in the pool that "
    "`/audit-fix deferred` can take"
)

#: Ledger verdict to the L2.5 count it tallies against. DEFERRED is absent on purpose: a
#: finding passed on unverified received no verdict, so it gets no ledger row. STALE is
#: present: a DEFERRED run's verifier gives it, and it gets a row like any other verdict.
_VERDICT_COUNTS = {verdict: count for verdict, count in layer_outputs.COUNT_OF.items()
                   if verdict != "DEFERRED"}


def _need(counts: dict, key: str, layer: str) -> int:
    value = counts.get(key)
    if value is None:
        raise RecordRefused(f"{layer} needs --{key.replace('_', '-')} <N>")
    if int(value) < 0:
        raise RecordRefused(f"{layer} --{key.replace('_', '-')} cannot be negative")
    return int(value)


def _optional(counts: dict, key: str, layer: str) -> int:
    value = counts.get(key)
    if value is None:
        return 0
    if int(value) < 0:
        raise RecordRefused(f"{layer} --{key.replace('_', '-')} cannot be negative")
    return int(value)


def _wrong_total(run_id: str, judged: int, note: str, root) -> str:
    """Why the ledger rows of `run_id` are too few or too many for `judged` verdicts, and what to
    do about it."""
    rows = ps._run_verdicts(root, run_id)
    per_finding = collections.Counter(finding_of(row) for row in rows)
    unnamed = per_finding.pop(None, 0)
    repeated = [str(finding) for finding, count in per_finding.items() if count > 1]
    named = f"More than one row for {', '.join(repeated)}. " if repeated else ""
    if unnamed:
        named += f"{unnamed} row(s) with a finding_id that is missing, empty or not a string. "
    told = (
        f"the disposition ledger holds {len(rows)} row(s) for run {run_id} but L2.5 recorded "
        f"{judged} verdicts{note}. Each verdict, PRIOR_FP included, has one row in "
        f'.claude/audits/AUDITOR_SCORECARD.jsonl with "run_id": "{run_id}", and a DEFERRED '
        f"finding has none. {named}"
    )
    if len(rows) < judged:
        told += ("Append the missing row(s), or correct the counts and the L2.5 file if a finding "
                 "was passed on unverified. ")
        return told + HOW_TO_CORRECT if named else told.rstrip()
    if not named:
        told += ("Either a row is for a finding that got no verdict, or the counts are too low. If "
                 "the counts are wrong, correct them and the L2.5 file. If a row is wrong, "
                 "withdraw it. ")
    return told + HOW_TO_CORRECT


def _check_ledger(state: PipelineState, given: dict[str, int], judged: int, root) -> None:
    """Refuse an L2.5 whose verdict counts, `given`, are not the rows its ledger holds."""
    tally, malformed = ps._ledger_rows(root, state.run_id)
    note = f" ({malformed} malformed line(s) skipped)" if malformed else ""
    if sum(tally.values()) != judged:
        raise RecordRefused(_wrong_total(state.run_id, judged, note, root))
    unknown = sorted(set(tally) - set(_VERDICT_COUNTS))
    mismatched = [
        f"{verdict}: ledger {tally.get(verdict, 0)}, --{key} {given[key]}"
        for verdict, key in _VERDICT_COUNTS.items()
        if tally.get(verdict, 0) != given[key]
    ]
    if unknown or mismatched:
        detail = "; ".join(
            mismatched + [f"unknown verdict {v!r}" for v in unknown]
        )
        raise RecordRefused(
            f"the disposition ledger for run {state.run_id} disagrees with the L2.5 "
            f"counts ({detail}){note}; each ledger row's verdict must be one of "
            f"{', '.join(_VERDICT_COUNTS)}. If the counts are wrong, correct them and the L2.5 "
            f"file. {HOW_TO_CORRECT}"
        )


def _check_ledger_findings(state: PipelineState, verdicts: dict[str, str], root) -> None:
    """Refuse an L2.5 file whose `verdicts` are not, finding by finding, the ledger's rows.

    `_check_ledger` compares totals, which two opposite verdicts, or a repeated row beside a
    missing one, leave equal. A tier that owes no ledger is not held to one.
    """
    if state.tier in core.LIGHT_TIERS:
        return
    judged = {i: verdict for i, verdict in verdicts.items() if verdict != "DEFERRED"}
    rows: dict[str, list[str]] = {}
    unknown: list[str] = []
    for row in ps.ledger_rows(root)[0]:
        if "verdict" not in row or str(row.get("run_id")) != state.run_id:
            continue
        finding = row.get("finding_id")
        if isinstance(finding, str) and finding in judged:
            rows.setdefault(finding, []).append(str(row["verdict"]))
        elif isinstance(finding, str) and finding:
            unknown.append(f"a row for {finding}, which the file gives no verdict")
        else:
            unknown.append(f"a row whose finding_id is {finding!r}")
    problems = [f"no row for {i}" for i in judged if i not in rows]
    problems += [f"more than one row for {i}" for i, given in rows.items() if len(given) > 1]
    problems += unknown
    problems += [f"{i} is {judged[i]} in the file but {given[0]} in its row"
                 for i, given in rows.items() if len(given) == 1 and given[0] != judged[i]]
    if problems:
        raise RecordRefused(
            f"the disposition ledger for run {state.run_id} disagrees with the L2.5 file: "
            f"{'; '.join(problems)}. Each finding the file gives a verdict other than DEFERRED "
            "has exactly one row for this run in .claude/audits/AUDITOR_SCORECARD.jsonl, with "
            "its finding_id and that verdict (Step 2.5b). If the file is wrong, correct it and "
            f"record L2.5 again. If a finding has no row, append it. {HOW_TO_CORRECT}"
        )


def _check_fp_reasons(state: PipelineState, root) -> None:
    """Refuse a FALSE_POSITIVE row that lacks its fields, or gives a reason this run cannot have."""
    fp_rows = ps._verdict_rows(root, state.run_id, "FALSE_POSITIVE")
    false_positives._check_fp_rows(fp_rows)
    scoped = [r["finding_id"] for r in fp_rows if r["fp_reason"] == "out_of_scope"]
    if not scoped:
        return
    given = f"FALSE_POSITIVE row(s) {', '.join(scoped)} give fp_reason out_of_scope"
    try:
        origin, mode = _origin(state, root)
    except LookupError as exc:
        raise RecordRefused(
            f"{given}, but it cannot be shown that this run does not follow a hunt, which has no "
            f"diff to be out of: {exc}; restore that summary, or give each of them UNCERTAIN, "
            f"which leaves it to a human, in the L2.5 file and the counts too. {HOW_TO_CORRECT}"
        ) from exc
    if mode == "HUNT":
        raise RecordRefused(
            f"{given}, but this run is or follows a hunt ({origin}), which audited whole files and "
            "has no diff to be out of; check whether each is known upstream instead (Step 2.5, "
            "criterion b′). Judge each of them again by the other criteria, then correct its row "
            "to what that judgement gives, verdict or fp_reason, and the L2.5 file and the counts "
            f"when the verdict changed. {HOW_TO_CORRECT}"
        )
    summary = next((s for s in deferred.load_summaries(root)[0] if s["run_id"] == origin), {})
    held = [i for i in scoped if i in (summary.get("declared_parked") or {})]
    if held:
        raise RecordRefused(
            f"FALSE_POSITIVE row(s) {', '.join(held)} give fp_reason out_of_scope, but run "
            f"{origin} confirmed each of them and left it unfixed, so it is in scope. Judge each "
            "of them again by the other criteria (§ Second Pass, D.4), then correct its row to "
            "what that judgement gives, verdict or fp_reason, and the L2.5 file and the counts "
            f"when the verdict changed. {HOW_TO_CORRECT}"
        )


def _check_l25_counts(state: PipelineState, counts: dict, root) -> None:
    layer = "L2.5"
    given = {
        k: _need(counts, k, layer) for k in ("confirmed", "fp", "uncertain", "duplicate")
    }
    # Findings passed on without a verdict (`checkpoint_gate._deferrable` says which): without
    # this count every run that passes one on would be refused here. The L2.5 file marks each of
    # them DEFERRED, and the ledger holds no row for them.
    unverified = _optional(counts, "unverified", layer)
    given["stale"] = _optional(counts, "stale", layer)
    given["prior_fp"] = _optional(counts, "prior_fp", layer)
    if unverified and state.mode in ("DEFERRED", "FIX"):
        raise RecordRefused(_NO_DEFERRAL)
    if given["stale"] and state.mode not in ("DEFERRED", "FIX"):
        raise RecordRefused(
            "--stale is for a DEFERRED or FIX run only: STALE means the code moved on since "
            "the run that found it, and a first run has no earlier run"
        )
    judged = sum(given.values())
    total = judged + unverified
    unique = ps._layer_count(state, "L2", "unique")
    if unique is not None and total != unique:
        raise RecordRefused(
            f"L2.5 accounts for {total} findings ({judged} verdicts, {unverified} "
            f"unverified) but L2 recorded {unique} unique; every consolidated finding "
            "needs exactly one verdict, or is counted with --unverified (and marked "
            "DEFERRED in the L2.5 file) when Step 2.5 passes it on unverified"
        )
    if state.tier not in core.LIGHT_TIERS:
        _check_ledger(state, given, judged, root)
        _check_fp_reasons(state, root)


def _check_l3_counts(state: PipelineState, counts: dict) -> None:
    if state.no_fix:
        raise RecordRefused(_NO_FIX_PLAN)
    layer = "L3"
    to_fix = _need(counts, "to_fix", layer)
    # `n_deferred`, not `deferred`: that name is kept free for the deferred-pass module
    # this file imports.
    n_deferred = _optional(counts, "deferred", layer)
    if n_deferred and state.mode == "DEFERRED":
        raise RecordRefused(_NO_DEFERRAL)
    n_queued = _optional(counts, "queue", layer)
    if n_queued and not ps._queues(state):
        raise RecordRefused(
            "--queue is refused: a LITE run, and one opened by an older version, fixes what "
            "it plans in this same run"
        )
    if to_fix and ps._queues(state) and state.mode != "DEFERRED":
        raise RecordRefused(
            f"L3 plans {to_fix} fix(es) in the audit run, which fixes nothing itself: a "
            "CONFIRMED P1 or P2 goes to `queue` (--queue), where each gets a run, a commit "
            "and a pull request of its own, and a P3 to `deferred`"
        )
    confirmed = ps._layer_count(state, "L2.5", "confirmed")
    if confirmed is not None and to_fix + n_queued + n_deferred != confirmed:
        raise RecordRefused(
            f"L3 plans {to_fix} (--to-fix), queues {n_queued} (--queue) and defers "
            f"{n_deferred} (--deferred) but L2.5 confirmed {confirmed}; every confirmed "
            "finding is planned, queued or deferred"
        )


def _check_counts(layer: str, state: PipelineState, counts: dict, root) -> None:
    if layer == "L2":
        _need(counts, "unique", layer)
    elif layer == "L2.5":
        _check_l25_counts(state, counts, root)
    elif layer == "L3":
        _check_l3_counts(state, counts)


def _deferral_label(finding: dict) -> str:
    if finding["priority"] == "P3":
        return f'{finding["id"]} (P3 {finding.get("defect_class")})'
    return f'{finding["id"]} ({finding["priority"]})'


def _deferral_rule(tier: str) -> str:
    """What L2.5 may pass on unverified on a run of `tier`, and how to give a verdict instead."""
    if tier in core.LIGHT_TIERS:
        allowed = "P2 and P3 findings"
    else:
        *others, last = layer_outputs.DEFERRABLE_P3_CLASSES
        allowed = f"a P3 of class {', '.join(others)} or {last}"
    if tier == "LITE":
        way_out = ('Give each finding named CONFIRMED, with "settled_by", when a tool confirms it, '
                   "and UNCERTAIN when none does")
    else:
        way_out = ("Have fp-check verify each finding named and record its verdict, UNCERTAIN when "
                   "it cannot settle it")
    return f"on {tier} it may pass on unverified only {allowed}. {way_out}"


def _origin(state: PipelineState, root) -> tuple[str, str | None]:
    """The run that first audited what this run judges, and its mode.

    A DEFERRED or FIX run judges findings of the run it follows, so the chain is walked through
    the summaries to a run that is neither, which may be this run itself. The mode is None when
    the chain begins with a `commit:<sha>`, which left no summary by design. Raises LookupError
    for a link that should have a summary and has no usable one: the origin is then unknown.
    """
    summaries = {s["run_id"]: s for s in deferred.load_summaries(root)[0]}
    run_id, mode, parent = state.run_id, state.mode, state.parent
    seen = {run_id}
    while mode in ("DEFERRED", "FIX"):
        if not isinstance(parent, str):
            raise LookupError(f"the summary of run {run_id} does not name the run it follows")
        if parent.startswith("commit:"):
            return parent, None
        if parent in seen:
            raise LookupError(f"the summary of run {run_id} leads back to run {parent}")
        if parent not in summaries:
            raise LookupError(f"run {parent}, which run {run_id} follows, has no readable summary "
                              "under .claude/audits/runs/")
        seen.add(parent)
        run_id, summary = parent, summaries[parent]
        mode, parent = summary.get("mode"), summary.get("parent")
    if mode not in ps.MODES:
        raise LookupError(f"the summary of run {run_id} gives no known mode")
    return run_id, mode


def _held_to_pool(state: PipelineState, findings: list, root) -> None:
    """Refuse a DEFERRED run's L2 unless it holds exactly its parent's pool, at its priorities.

    The parent's pool is consumed when this run closes, so an L2 that dropped a pool finding
    would lose it for good, and one that added a finding, or lowered a priority, would carry
    into the run what the parent never deferred. The pool and the priorities are read from the
    parent's summary and its stored L2 file, not from this run's L1. Duplicates are therefore
    not merged here: each keeps its id and gets the DUPLICATE verdict at L2.5.
    """
    summaries, _ = deferred.load_summaries(root)
    summary = next((s for s in summaries if s["run_id"] == state.parent), None)
    if summary is None:
        raise layer_outputs.ShapeError(
            f"the parent run {state.parent!r} has no readable summary under "
            ".claude/audits/runs/, so this deferred run's L2 cannot be checked against its pool; "
            "restore that summary, or abort this run"
        )
    if summary.get(deferred.PARKED_REFUSED):
        raise layer_outputs.ShapeError(
            f"the pool of parent run {state.parent} cannot be loaded "
            f"({summary[deferred.PARKED_REFUSED]})"
        )
    try:
        pool = {f["id"]: f.get("priority") for f in deferred.findings_for(root, summary)}
    except LookupError as exc:
        raise layer_outputs.ShapeError(
            f"the pool of parent run {state.parent} cannot be loaded ({exc})"
        ) from exc
    ids = [f["id"] for f in findings]
    missing = [i for i in pool if i not in ids]
    extra = [i for i in ids if i not in pool]
    if missing or extra:
        wrong = ([f"lacks {', '.join(missing)}"] if missing else []) + \
                ([f"adds {', '.join(extra)}"] if extra else [])
        raise layer_outputs.ShapeError(
            f"a deferred run's L2 holds exactly the pool of run {state.parent}, but it "
            f"{' and '.join(wrong)}; re-anchor every pool finding under its own id, merging "
            "none (a duplicate gets the DUPLICATE verdict at L2.5) and adding none"
        )
    changed = [f"{f['id']} ({f['priority']}, the parent's {pool.get(f['id'])})"
               for f in findings if f["priority"] != pool.get(f["id"])]
    if changed:
        raise layer_outputs.ShapeError(
            "a deferred run's L2 keeps the parent's priorities, but it changes "
            f"{', '.join(changed)}"
        )


def _check_queue_priorities(plan: dict[str, list[str]], priority: dict[str, str]) -> None:
    """P1 and P2 are queued, for a run each; a P3 never is."""
    batched = [f"{i} ({priority[i]})" for i in plan["to_fix"] if priority[i] != "P3"]
    if batched:
        raise layer_outputs.ShapeError(
            f"L3 plans {', '.join(batched)} in this run; a P1 or P2 goes to `queue`, for a fix "
            "run of its own")
    queued = [f"{i} (P3)" for i in plan["queue"] if priority[i] == "P3"]
    if queued:
        raise layer_outputs.ShapeError(
            f"L3 queues {', '.join(queued)}; only a P1 or P2 gets a fix run of its own")


def _check_l4(state: PipelineState, value, fixes: list[dict], root) -> None:
    """Refuse an L4 that answers a finding L2.5 did not confirm, or that does not answer L3's plan
    (`plan_answer`). An empty one over an empty plan needs no verdict."""
    answered = sorted({f["finding"] for f in fixes})
    unplanned = state.mode != "FIX" and not ps._layer_count(state, "L3", "to_fix")
    if unplanned and not answered and not layer_outputs.l4_parked(value):
        return
    verdicts = false_positives.stored_verdicts(
        state, root, "L4 cannot be recorded",
        way_out="Undo this run's edits and only those, the files it added included, then end the "
        'run with `python -m cca_checks pipeline abort --reason "<why>"` and start again (a fix '
        "run with `/audit-fix continue`)")
    wrong = [f"{i} ({verdicts.get(i, 'L2.5 judged no such finding')})" for i in answered
             if verdicts.get(i) != "CONFIRMED"]
    if wrong:
        way_out = ("correct or remove those entries, undo the edits made only for them, and record "
                   "L4 again")
        if state.mode == "FIX":
            kind = "dropped" if verdicts.get(str(state.finding)) in (
                "STALE", "FALSE_POSITIVE", "DUPLICATE", "PRIOR_FP") else "blocked"
            way_out = ("undo this run's edits, end the run with `python -m cca_checks pipeline "
                       f'end-fix --as {kind} --reason "<why>"` and close it')
        raise layer_outputs.ShapeError(
            f"L4 answers {', '.join(wrong)}, but a fix answers a finding L2.5 CONFIRMED; {way_out}")
    plan_answer.check(state, value, fixes, verdicts, root)


def _check_shape(layer: str, state: PipelineState, counts: dict, data: bytes, root) -> None:
    """Refuse an L2, L2.5 or L3 file that disagrees with its counts or with the earlier files,
    and an L4 file the ledger could not read back, that answers a finding L2.5 did not confirm, or
    that leaves out a finding L3 planned without declaring it parked.

    Also the one place a deferral is held to its priority: at L2.5 a P1 is never passed on
    unverified, any P2 or P3 may be DEFERRED on FAST and LITE, and on STANDARD and DEEP only a P3
    whose defect class claims no behaviour change (`layer_outputs.DEFERRABLE_P3_CLASSES`); at L3 a
    P1 is never deferred. A DEFERRED run's L2 is held to its parent's pool (see `_held_to_pool`),
    unless the parent is a `commit:<sha>`, which left no stored pool.
    """
    value = json.loads(data)
    try:
        if layer == "L2":
            findings = layer_outputs.l2_findings(value, counts["unique"])
            layer_outputs.l2_defect_classes(findings, state.tier)
            layer_outputs.l2_places(findings)
            if state.mode == "DEFERRED" and not (state.parent or "").startswith("commit:"):
                _held_to_pool(state, findings, root)
        elif layer == "L2.5":
            l2 = ps._stored_l2(state, root)
            verdicts = layer_outputs.l25_verdicts(value, counts, [r["id"] for r in l2])
            row = {r["id"]: r for r in l2}
            barred = [
                _deferral_label(row[i]) for i, v in verdicts.items()
                if v == "DEFERRED" and not checkpoint_gate._deferrable(state.tier, row[i])
            ]
            if barred:
                raise layer_outputs.ShapeError(
                    f"L2.5 defers {', '.join(barred)}, but {_deferral_rule(state.tier)}"
                )
            checkpoint_gate._check_checkpoint_results(state, value)
            false_positives._check_prior_fp(state, value, root)
            _check_ledger_findings(state, verdicts, root)
            if state.tier == "LITE":
                _settle_again(value, row, root)
        elif layer == "L3":
            l2 = ps._stored_l2(state, root)
            l25 = ps._stored_l25(state, root, [r["id"] for r in l2])
            plan = layer_outputs.l3_plan(
                value, counts["to_fix"], counts.get("deferred", 0), l25,
                counts.get("queue", 0) if ps._queues(state) else None)
            priority = {r["id"]: r["priority"] for r in l2}
            barred = [i for i in plan["deferred"] if priority[i] == "P1"]
            if barred:
                raise layer_outputs.ShapeError(
                    f"L3 defers {', '.join(barred)} (P1); a confirmed P1 is always fixed"
                )
            if ps._queues(state):
                _check_queue_priorities(plan, priority)
        elif layer == "L4":
            # The ledger reads this file back at resolve; a shape it cannot read lost every
            # fix of 12 runs as "no ledger rows could be built" (2026-10-21 to 2026-10-27).
            fixes = layer_outputs.l4_fixes(value)
            others = sorted({f["finding"] for f in fixes} - {state.finding})
            if state.mode == "FIX" and others:
                raise layer_outputs.ShapeError(
                    f"L4 answers {', '.join(others)}, but this run fixes {state.finding} only; "
                    "another finding is fixed in a run of its own")
            _check_l4(state, value, fixes, root)
    except layer_outputs.ShapeError as exc:
        raise RecordRefused(str(exc)) from exc

#: The verdicts a LITE run's L2.5 may give. FALSE_POSITIVE and DUPLICATE are fp-check's judgement,
#: which a LITE run has none of; STALE belongs to a DEFERRED run, which is never LITE.
_LITE_VERDICTS = ("CONFIRMED", "UNCERTAIN", "DEFERRED", "PRIOR_FP")


def _settle_again(verdicts: list, findings: dict, root) -> None:
    """Refuse a LITE L2.5 that dismisses a finding, or whose CONFIRMED no tool gives again.

    A LITE run has no fp-check, and no tool dismisses a finding in its place: a FALSE_POSITIVE is
    refused whatever it names, before any tool runs. A CONFIRMED stands only on a tool's verdict,
    and the agent's copy of it is not trusted: each such row names in `settled_by` either the
    claim (`claim_type`, the finding's own `file` and `line`, an optional `symbol`) or the repro
    (`repro`, an optional `expect_error`), and the same checker runs here. A different answer, or
    a row naming neither, refuses the record.
    """
    if pathlib.Path(root).resolve() != pathlib.Path.cwd().resolve():
        raise RecordRefused(
            "a LITE run records L2.5 from its root: the checkers resolve the findings' files "
            "against the working directory"
        )
    for row in verdicts:
        verdict = row["verdict"]
        if verdict == "FALSE_POSITIVE":
            raise RecordRefused(
                f"L2.5 gives {row['id']} FALSE_POSITIVE, but on a LITE run no tool dismisses a "
                "finding: one that finds nothing found nothing of the kind it checks for. Give a "
                "P1 UNCERTAIN and a P2 or P3 DEFERRED, and keep what the tool said in the row"
            )
        if verdict not in _LITE_VERDICTS:
            raise RecordRefused(
                f"L2.5 gives {row['id']} {verdict}, which a LITE run cannot: only "
                f"{', '.join(_LITE_VERDICTS)}"
            )
    for row in verdicts:
        if row["verdict"] != "CONFIRMED":
            continue
        how = row.get("settled_by")
        finding = findings[row["id"]]
        if isinstance(how, dict) and isinstance(how.get("repro"), str):
            args = argparse.Namespace(finding_id=row["id"], test=how["repro"],
                                      expect_error=how.get("expect_error"))
            again = settle._repro(args)
        elif isinstance(how, dict) and isinstance(how.get("claim_type"), str):
            if (str(how.get("file")).replace("\\", "/"), str(how.get("line"))) != \
                    (str(finding.get("file")).replace("\\", "/"), str(finding.get("line"))):
                raise RecordRefused(
                    f"{row['id']} is settled at {how.get('file')}:{how.get('line')}, but L2 put "
                    f"it at {finding.get('file')}:{finding.get('line')}; a claim is checked at "
                    "the finding's own place"
                )
            args = argparse.Namespace(finding_id=row["id"], file=str(how["file"]),
                                      line=int(how["line"]), symbol=how.get("symbol") or "",
                                      sink_class=how.get("sink_class") or "")
            again = settle._check(how["claim_type"], args)
        else:
            raise RecordRefused(
                f"L2.5 gives {row['id']} CONFIRMED with no \"settled_by\": on a LITE run only a "
                "tool confirms a finding; name the `check` claim or the `repro` test that did, or "
                "give a P1 UNCERTAIN and a P2 or P3 DEFERRED"
            )
        if again.verdict != "CONFIRMED":
            raise RecordRefused(
                f"L2.5 gives {row['id']} CONFIRMED, but {again.source} says {again.verdict} now "
                f"({again.evidence})"
            )
