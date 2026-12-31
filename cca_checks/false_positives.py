"""What a run may say about a false positive, from its ledger row at L2.5 to L6's decision.

A false positive can later suppress a finding (PRIOR_FP), so each step is held to the code and to
the matcher, never to the orchestrator's word.
"""

from __future__ import annotations

import pathlib

from . import deferred, layer_outputs
from . import pipeline_state as ps
from .disposition_ledger import HOW_TO_CORRECT
from .pipeline_state import PipelineState, RecordRefused, core

#: Why fp-check called a finding FALSE_POSITIVE (Step 2.5b). Only `not_real` (criteria a and c)
#: may become a suppressing record: an out-of-scope finding sits on unchanged code by
#: construction, so its record would suppress a real defect the first time that code is in
#: scope, and a settled one is the settled-decisions block's.
FP_REASONS = ("not_real", "out_of_scope", "settled")

#: Fields Step 2.5b adds to a FALSE_POSITIVE row, beside the common ones.
FP_FIELDS = ("finding_id", "file", "line", "symbol", "code_sha", "claim", "evidence_refs",
             "fp_reason")

#: Run files the false-positive path reads, under .claude/audits/runs/<run_id>/.
FP_ANCHORS = "fp_anchors.json"

FP_RECORDS = "fp-records.json"

L6_DECISIONS = ("ACCEPT", "REJECT")


def _check_fp_rows(rows: list[dict]) -> None:
    """Refuse a FALSE_POSITIVE row without the fields a suppressing record is built from.

    The anchor fields are checked against the code by `_fp_anchors`; here only their presence,
    and the reason code, which decides whether the row may ever suppress anything.
    """
    for n, row in enumerate(rows, 1):
        name = row.get("finding_id") if isinstance(row.get("finding_id"), str) else f"#{n}"
        missing = [k for k in FP_FIELDS if k not in row]
        if missing:
            raise RecordRefused(
                f"FALSE_POSITIVE row {name} lacks {', '.join(missing)}; Step 2.5b gives every "
                f"false positive {', '.join(FP_FIELDS)}. {HOW_TO_CORRECT}"
            )
        if row["fp_reason"] not in FP_REASONS:
            raise RecordRefused(
                f"FALSE_POSITIVE row {name} has fp_reason {row['fp_reason']!r}; expected one of "
                f"{', '.join(FP_REASONS)} (Step 2.5b). {HOW_TO_CORRECT}"
            )
        refs = row["evidence_refs"]
        if not (isinstance(row["finding_id"], str) and row["finding_id"]
                and isinstance(row["claim"], str) and row["claim"].strip()
                and isinstance(refs, list) and all(isinstance(r, str) for r in refs)):
            raise RecordRefused(
                f"FALSE_POSITIVE row {name} needs a non-empty finding_id and claim, and "
                f'evidence_refs as a list of "file:line" strings. {HOW_TO_CORRECT}'
            )


def _ref(ref: str) -> tuple[str, int]:
    """("file", line) from an evidence ref "file:line"; a ref with no line is file level."""
    file, sep, line = ref.rpartition(":")
    if sep and line.strip().isdigit() and file:
        return file, int(line)
    return ref, 0


def _fp_anchors(state: PipelineState, root) -> dict[str, dict]:
    """Anchor every false positive of this run over the code it was judged on, now, at L2.5.

    Returns finding id to `{"anchors": [...], "errors": [...], "finding": {...}}`: the finding's
    own place first, then each evidence location, so a record built from it lapses when either
    changes, and the finding's `category`, `priority` and `high_stakes` as L2 recorded them,
    which the record takes rather than the row's. A row is refused when it names no finding of
    L2, sits at another place than L2's finding, or gives a `symbol` and `code_sha` that disagree
    with the code: those are copied from `python -m cca_checks bugs anchors --at <file>:<line>`,
    never written by hand, because a record that suppresses must pin the code it was judged on.
    """
    from .bugs.anchors import anchor_for

    try:
        l2 = {f["id"]: f for f in ps._stored_l2(state, root)}
    except layer_outputs.ShapeError as exc:
        raise RecordRefused(str(exc)) from exc
    out: dict[str, dict] = {}
    for row in ps._verdict_rows(root, state.run_id, "FALSE_POSITIVE"):
        finding = row["finding_id"]
        found = l2.get(finding)
        if found is None:
            raise RecordRefused(
                f"FALSE_POSITIVE row {finding} names no finding of L2; finding_id is the L2 id. "
                f"{HOW_TO_CORRECT}"
            )
        if (str(row["file"]).replace("\\", "/"), str(row["line"])) != \
                (str(found.get("file")).replace("\\", "/"), str(found.get("line"))):
            raise RecordRefused(
                f"FALSE_POSITIVE row {finding} is at {row['file']}:{row['line']}, but L2 put "
                f"{finding} at {found.get('file')}:{found.get('line')}; file and line are the "
                "finding's own place, and a mitigation's place goes in evidence_refs. "
                f"{HOW_TO_CORRECT}"
            )
        facts: dict = {"anchors": [], "errors": [], "finding": {
            "category": found.get("category"), "priority": found.get("priority"),
            "high_stakes": found.get("high_stakes") is not False}}
        places = [(row["file"], row["line"]), *(_ref(r) for r in row["evidence_refs"])]
        for index, (file, line) in enumerate(places):
            try:
                number = max(int(line or 0), 0)
                anchor = anchor_for(pathlib.Path(root), str(file), number).to_json()
            except (OSError, ValueError, TypeError) as exc:
                anchor = None
                facts["errors"].append(f"{file}:{line}: {type(exc).__name__}")
            if index == 0:
                want = (anchor or {}).get("symbol"), (anchor or {}).get("code_sha")
                if (row.get("symbol"), row.get("code_sha")) != want:
                    raise RecordRefused(
                        f"FALSE_POSITIVE row {finding} gives symbol {row.get('symbol')!r} and "
                        f"code_sha {row.get('code_sha')!r}, but {file}:{line} is {want[0]!r} "
                        f"{want[1]!r} now; copy both from `python -m cca_checks bugs anchors "
                        f"--at {file}:{line}`. {HOW_TO_CORRECT}"
                    )
            if anchor is not None and anchor not in facts["anchors"]:
                facts["anchors"].append(anchor)
        out[finding] = facts
    return out


def _prior_fp_matches(state: PipelineState, root) -> dict[str, dict]:
    """Finding id to the record that suppresses it, computed here, never read from a file.

    The matcher runs again over L2 as it was recorded, the saved `recall_records` answer of this
    run (FP_RECORDS) and the checkout, with the ledger's retractions and the switch read now. So
    a match file left from an earlier L2, a hand-written one, or one computed from an edited L2
    file suppresses nothing the gate does not also derive. Without a saved answer nothing is
    suppressed.
    """
    path = deferred.runs_dir(root) / state.run_id / FP_RECORDS
    if state.mode != "DIFF" or not path.exists():
        # Step 2.4 runs in DIFF mode only: a hunt reads no record of the user's own projects,
        # and a deferred run's pool was already through fp-check's verdicts once.
        return {}
    from .bugs import envelope, match_fp, query_anchors
    from .bugs.gitread import GitError, remote_repo
    from .bugs.store import bugs_dir

    _, value, why = envelope.load(path)
    if why:
        raise RecordRefused(
            f"{path.as_posix()} is not a recall_records answer ({why}); save the raw answer "
            "again, or delete the file to suppress nothing"
        )
    try:
        l2 = ps._stored_l2(state, root)
    except layer_outputs.ShapeError as exc:
        raise RecordRefused(str(exc)) from exc
    try:
        repo = remote_repo(pathlib.Path(root))
    except (OSError, GitError):
        repo = None
    retracted, known, blocked = match_fp.ledger_facts(bugs_dir())
    matches = match_fp.match(query_anchors.locate(pathlib.Path(root), l2), value, repo=repo,
                             retracted=retracted, local=query_anchors.local_sha(pathlib.Path(root)),
                             known=known, blocked=blocked)
    return {m.finding_id: m.to_json() for m in matches if m.action == match_fp.SUPPRESS}


def _check_prior_fp(state: PipelineState, l25: list, root) -> None:
    """PRIOR_FP is the matcher's verdict, never the orchestrator's: refuse any disagreement.

    Each PRIOR_FP in the L2.5 file must be a suppression `_prior_fp_matches` derives, carrying
    the same `record_id`, and each such suppression must be a PRIOR_FP: a suppression is kept
    visible, and no finding is suppressed by hand. On STANDARD and DEEP each PRIOR_FP ledger row
    names the same record in `prior_fp_record`.
    """
    suppress = _prior_fp_matches(state, root)
    given = {r["id"]: r for r in l25 if isinstance(r, dict) and r.get("verdict") == "PRIOR_FP"}
    unmatched = sorted(set(given) - set(suppress))
    dropped = sorted(set(suppress) - set(given))
    wrong = sorted(i for i in set(given) & set(suppress)
                   if given[i].get("record_id") != suppress[i].get("record_id"))
    problems = ([f"{', '.join(unmatched)} is PRIOR_FP but the matcher did not suppress it"]
                if unmatched else []) + \
               ([f"the matcher suppressed {', '.join(dropped)}, which L2.5 does not mark "
                 "PRIOR_FP"] if dropped else []) + \
               ([f"{', '.join(wrong)} names a record_id other than the matcher's"]
                if wrong else [])
    repair = ""
    if not problems and state.tier not in core.LIGHT_TIERS:
        rows = {str(r.get("finding_id")): r
                for r in ps._verdict_rows(root, state.run_id, "PRIOR_FP")}
        bad = sorted(i for i in given if (rows.get(i) or {}).get("prior_fp_record")
                     != suppress[i].get("record_id"))
        if bad:
            problems.append(f"the PRIOR_FP ledger rows of {', '.join(bad)} need finding_id "
                            "and prior_fp_record equal to the matcher's record_id")
            repair = f". {HOW_TO_CORRECT}"
    if problems:
        raise RecordRefused(
            "; ".join(problems) + f". PRIOR_FP comes only from the matcher, which record "
            f"L2.5 runs again over L2 and .claude/audits/runs/{state.run_id}/{FP_RECORDS}; "
            f"`python -m cca_checks bugs match-fp` shows what it decides{repair}"
        )


def stored_verdicts(state: PipelineState, root, refused: str, after_l4: str = "",
                    way_out: str = "") -> dict[str, str]:
    """L2.5's verdicts (id to verdict), read from its stored file as it was recorded.

    A stored file that is lost or disagrees with its counts is refused, never read as empty.
    `refused` opens the refusal with what cannot be done. The rest names a way out: once L4 is
    recorded it is an abort, and `after_l4` says what becomes of the fixes. A caller that gives
    `way_out` has that text printed instead, whether L4 is recorded or not.
    """
    try:
        l2 = ps._stored_l2(state, root)
        return ps._stored_l25(state, root, [r["id"] for r in l2])
    except layer_outputs.ShapeError as exc:
        problem, _, again = str(exc).rpartition("; ")
        abort = '`python -m cca_checks pipeline abort --reason "<why>"`'
        if not way_out and "L4" in state.layers:
            way_out = f"This run has recorded L4: end the run with {abort}, {after_l4}"
        elif not way_out:
            way_out = (f"To repair it, {again}, then each later layer this run owes, in order; if "
                       f"one of them is refused, end the run with {abort} and start again")
        raise RecordRefused(
            f"{refused} without the verdicts of L2.5: {problem}. {way_out}"
        ) from exc


def _check_l6(state: PipelineState, detail: str, value: object | None, root) -> None:
    """Refuse an L6 whose false-positive acceptance is missing or malformed.

    The architect returns ACCEPT or REJECT with a reason for every FALSE_POSITIVE of L2.5, in
    `{"fp_acceptance": [{"id", "decision", "reason"}]}`. An APPROVED verdict needs one entry per
    false positive: only an accepted one, in an APPROVED run, can become a suppressing record.
    Any other verdict without a file decides no false positive, and needs none of this.
    """
    approved = detail.strip().upper() == core.APPROVING_VERDICT
    if value is None and not approved:
        return
    verdicts = stored_verdicts(
        state, root, "L6 cannot be recorded",
        "revert its edits and start again (a fix run with `/audit-fix continue`)")
    fps = [i for i, verdict in verdicts.items() if verdict == "FALSE_POSITIVE"]
    if value is None:
        if fps:
            raise RecordRefused(
                f"L6 APPROVED needs --output with the architect's ACCEPT or REJECT for each "
                f"false positive ({', '.join(fps)}): a JSON object "
                '{"fp_acceptance": [{"id", "decision", "reason"}]} under .claude/audits/'
            )
        return
    entries = value.get("fp_acceptance") if isinstance(value, dict) else None
    if not isinstance(entries, list):
        raise RecordRefused('L6\'s file must be a JSON object with an "fp_acceptance" array')
    seen: list[str] = []
    for n, entry in enumerate(entries):
        if not (isinstance(entry, dict) and isinstance(entry.get("id"), str)
                and entry.get("decision") in L6_DECISIONS
                and isinstance(entry.get("reason"), str) and entry["reason"].strip()):
            raise RecordRefused(
                f"L6 fp_acceptance entry {n} needs an id, a decision of ACCEPT or REJECT and a "
                "non-empty reason"
            )
        if entry["id"] not in fps:
            raise RecordRefused(
                f"L6 accepts or rejects {entry['id']}, which L2.5 did not mark FALSE_POSITIVE"
            )
        if entry["id"] in seen:
            raise RecordRefused(f"L6 decides {entry['id']} more than once")
        seen.append(entry["id"])
    missing = [i for i in fps if i not in seen]
    if approved and missing:
        raise RecordRefused(
            f"L6 APPROVED has no ACCEPT or REJECT for {', '.join(missing)}; the architect "
            "decides every false positive"
        )


def disputed_fps(state: PipelineState, root) -> list[str]:
    """The false positives the architect rejected: UNCERTAIN, for a human."""
    value = ps._stored_json(state, "L6", root)
    entries = value.get("fp_acceptance") if isinstance(value, dict) else None
    return [e["id"] for e in entries or [] if isinstance(e, dict)
            and e.get("decision") == "REJECT" and isinstance(e.get("id"), str)]
