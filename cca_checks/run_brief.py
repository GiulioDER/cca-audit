"""The prior-bugs brief of a run: the gate that asks for it at L1, and what it gave the auditors."""

from __future__ import annotations

import json
import pathlib

from . import deferred
from . import pipeline_state as ps
from .pipeline_state import PipelineState, RecordRefused, core

#: The receipt `bugs brief --out` writes (Step 1's local reader path), and the saved
#: `recall_records` answer Step 1 renders the prior-bugs block from. The launch guard's names.
LOCAL_PRIOR, PRIOR_RECORDS = core.BRIEF_FILES

PRIOR_CODE = "prior-code.json"


def _check_prior_brief(state: PipelineState, root) -> None:
    """Refuse a DIFF or HUNT run's L1 unless Step 1 left a prior-bugs brief in its run directory.

    Step 1 was prose with no gate, and measured 2026-10-27 over the previous 48 hours, 13
    Claude Code runs dispatched their auditors without building the brief while every Codex
    run built it. Either file shows the step ran: the hosted answer or the local receipt,
    which `bugs brief` writes even when the reader is unavailable. A deferred pass dispatches
    no L1 auditors, so it is not asked for one.
    """
    if state.mode not in ("DIFF", "HUNT"):
        return
    run = deferred.runs_dir(root) / state.run_id
    if (run / LOCAL_PRIOR).is_file() or (run / PRIOR_RECORDS).is_file():
        return
    where = f".claude/audits/runs/{state.run_id}"
    raise RecordRefused(
        f"L1 needs the prior-bugs brief first, and {where}/ holds neither {LOCAL_PRIOR} nor "
        f"{PRIOR_RECORDS}. Run `python -P -m cca_checks bugs brief --root <target Git root> "
        f"--out {where}/{LOCAL_PRIOR} --files <FILES>` (on Python 3.10, which has no -P, run "
        f"it without -P from outside the audited repository, with --root and --out given as "
        f"absolute paths; or save the hosted recall_records "
        f"answer as {where}/{PRIOR_RECORDS}; a hunt that must read no memory passes "
        "`--skipped <unresolved-root|own-checkout>` instead of --root and --files), paste its "
        "output into every auditor prompt as Step 1 of audit-fix.md says, then record again"
    )


def _saved_brief_answer(state: PipelineState, root) -> tuple[list[dict], str | None] | None:
    """(the records of the answer this DIFF run saved, its repository), or None without one.

    The records are empty, and the repository None, when the answer or the origin cannot be
    read: the brief then listed nothing, which is what the counts must say.
    """
    path = deferred.runs_dir(root) / state.run_id / PRIOR_RECORDS
    if state.mode != "DIFF" or not path.is_file():
        return None
    if memory_arm(state, root) == "holdout":
        return [], None  # the holdout's blocks selected nothing from the saved answer
    from .bugs import envelope
    from .bugs.gitread import GitError, remote_repo

    records, _, why = envelope.load(path)
    try:
        repo = remote_repo(pathlib.Path(root))
    except (OSError, GitError):
        repo = None
    if why or repo is None:
        return [], None
    return records, repo

_BRIEF_LINE = core.BRIEF_LINE  # the launch guard's own rule, so both list the same records


def _local_brief(state: PipelineState, root) -> tuple[str, list[tuple[str, str, str]]] | None:
    """(status, [(kind, id, match)]) from this run's `bugs brief` receipt, or None without one.

    The lines are the reader block's own BUG and LESSON lines, so they are the records the
    auditors were given. A receipt that cannot be read lists nothing, under status
    `unreadable`, which is what the counts must then say.
    """
    path = deferred.runs_dir(root) / state.run_id / LOCAL_PRIOR
    if not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unreadable", []
    if not isinstance(receipt, dict):
        return "unreadable", []
    block = receipt.get("block")
    lines = _BRIEF_LINE.findall(block) if isinstance(block, str) else []
    return str(receipt.get("status") or "unreadable"), lines


def prior_block_counts(state: PipelineState, root) -> dict[str, int] | None:
    """The anchored prior-bugs block's record count by anchor match, or None without one.

    Counted with the block's own selection from the answer this run saved, so the counts are
    the block the auditors were given. They are what the measurement trigger reads: twelve
    DIFF runs whose block held an exact or symbol_changed record, across two repositories.
    Without a hosted answer they are counted from the local receipt's BUG lines: until
    2026-10-28 they were not, so every run on the local path reported no block at all.
    """
    from .bugs import prior

    saved = _saved_brief_answer(state, root)
    if saved is None:
        local = _local_brief(state, root) if state.mode == "DIFF" else None
        if local is None:
            return None
        return {m: sum(1 for k, _, got in local[1] if k == "BUG" and got == m)
                for m in prior.MATCH_ORDER}
    records, repo = saved
    return prior.block_counts(prior.select_records(records, repo) if repo else [])


def lessons_block_count(state: PipelineState, root) -> int | None:
    """How many lessons the LESSONS block gave the auditors, or None without a saved answer.

    Selected from the same answer as `prior_block_counts`, so a later replay can tell the runs
    whose brief held lessons from those whose brief did not, and ablate the block.
    """
    from .bugs import prior

    saved = _saved_brief_answer(state, root)
    if saved is None:
        local = _local_brief(state, root) if state.mode == "DIFF" else None
        return None if local is None else sum(1 for k, _, _ in local[1] if k == "LESSON")
    records, repo = saved
    return len(prior.select_lessons(records, repo)) if repo else 0


def _hosted_brief_ids(state: PipelineState, root) -> list[str]:
    """The ids the hosted blocks print: bugs first, then lessons, after the length cut.

    Taken from the render itself (`prior.printed_ids`), so a citation can be compared with
    exactly what the auditors saw. Empty when the answer or the origin cannot be read, or in a
    non-DIFF run: the brief then listed nothing.
    """
    from .bugs import envelope, prior

    saved = _saved_brief_answer(state, root)
    if saved is None:
        return []
    records, repo = saved
    if repo is None:  # unpacked first, so the type checker sees `repo` as a str below
        return []
    # The code answer labels the anchors and so lengthens the entries, as `bugs prior --code`
    # reads it: an unreadable one labels nothing.
    code, _, code_why = envelope.load(deferred.runs_dir(root) / state.run_id / PRIOR_CODE)
    return prior.printed_ids(prior.select_records(records, repo),
                             prior.select_lessons(records, repo), repo,
                             None if code_why else code)


def memory_arm(state: PipelineState, root) -> str | None:
    """The arm `memory-arm.json` assigned this run, `brief` or `holdout`; None when the file is
    absent, unreadable, or names another run (unknown is not an arm)."""
    from .bugs import holdout

    path = deferred.runs_dir(root) / state.run_id / holdout.ARM_FILE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("run_id") != state.run_id:
        return None
    arm = value.get("arm")
    return arm if arm in holdout.ARMS else None


def memory_attribution(state: PipelineState, root) -> dict | None:
    """How many L2 findings cite prior-bug record ids, split by their L2.5 verdict.

    None, not zeros, when the run is not a DIFF run or its brief listed no id: unknown is not
    zero. A cited id is never refused. One the brief did not list (exact string match) is only
    counted as `unlisted`, so measuring cannot stop a run or push anyone to edit auditor output.
    A finding cites when `memory_ids` is a non-empty list of strings; one without the key is
    `missing`, one whose value is anything else is `malformed`, and neither is read further.
    A holdout run's auditors were shown no record, so its attribution is None too.
    """
    if memory_arm(state, root) == "holdout":
        return None
    brief = prior_brief(state, root) if state.mode == "DIFF" else None
    listed = set(brief.get("ids") or []) if brief else set()
    if not listed:
        return None
    findings = ps._stored_json(state, "L2", root)
    verdicts = ps._stored_json(state, "L2.5", root)
    by_id = {}
    for row in verdicts if isinstance(verdicts, list) else []:
        if isinstance(row, dict):
            by_id[row.get("id")] = row.get("verdict")
    out: dict = {"findings_citing": 0, "missing": 0, "malformed": 0,
           "by_verdict": {"CONFIRMED": 0, "FALSE_POSITIVE": 0, "other": 0},
           "confirmed_ids": [], "unlisted": 0, "cited_ids": [], "unlisted_ids": []}
    confirmed: set[str] = set()
    every: set[str] = set()
    for finding in findings if isinstance(findings, list) else []:
        if not isinstance(finding, dict):
            continue
        if "memory_ids" not in finding:
            out["missing"] += 1
            continue
        ids = finding["memory_ids"]
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            out["malformed"] += 1
            continue
        if not ids:
            continue
        cited = set(ids)
        out["findings_citing"] += 1
        # Per finding: an id two findings cite counts twice here. `unlisted_ids` below is the
        # distinct form, the one a share over distinct cited ids (`cited_ids`) divides.
        out["unlisted"] += len(cited - listed)
        every |= cited
        verdict = by_id.get(finding.get("id"))
        key = verdict if verdict in ("CONFIRMED", "FALSE_POSITIVE") else "other"
        out["by_verdict"][key] += 1
        if verdict == "CONFIRMED":
            confirmed |= cited
    out["confirmed_ids"] = sorted(confirmed)
    out["cited_ids"] = sorted(every)
    out["unlisted_ids"] = sorted(every - listed)
    return out


def prior_brief(state: PipelineState, root) -> dict | None:
    """Which Step 1 brief this run built, its status and the record ids it listed.

    Recorded for every mode, so the ledger can later say which prior bugs and lessons each
    run's auditors were shown, and a recurrence replay can join a new finding to them. A
    holdout run lists no hosted id, since its blocks printed none (`_saved_brief_answer`).
    """
    run = deferred.runs_dir(root) / state.run_id
    if (run / PRIOR_RECORDS).is_file():
        return {"source": "hosted", "ids": _hosted_brief_ids(state, root)}
    local = _local_brief(state, root)
    if local is None:
        return None
    status, lines = local
    return {"source": "local", "status": status, "ids": [i for _, i, _ in lines]}
