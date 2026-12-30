"""The shape of the work files L2, L2.5, L3, L4 and L5.4 store, checked when they are recorded.

`record` used to accept any JSON for these layers. A later run reads them back: the deferred
pass finds its findings by id in L2, and its pool in L2.5 and L3. A file that disagreed with the
counts recorded beside it would hand that run a different pool from the one the gate counted,
so here the file and the counts are made to agree.
"""

from __future__ import annotations

import re

PRIORITIES = ("P1", "P2", "P3")
#: The fixed classes a finding's `defect_class` names, in precedence order: a finding that fits
#: several takes the first. Defined in audit-fix.md, "Defect classes". `category` stays the
#: free-text slug that dedup, false-positive matching and the scorecard key on; this is the
#: field that can be counted across runs. `other` needs a `defect_class_reason`.
DEFECT_CLASSES = (
    "secret-exposure", "injection", "access-control", "path-containment", "fail-open",
    "race", "identity-mismatch",
    "data-integrity", "numeric", "logic-error", "input-validation", "error-handling",
    "resource-leak", "performance", "config-drift", "packaging-deploy", "test-weakness",
    "doc-drift", "duplication", "maintainability", "other",
)
#: The classes whose P3 findings claim no behaviour change, so L2.5 may pass them on
#: unverified even on STANDARD and DEEP. A P3 of any other class says the code does the
#: wrong thing (a wrong default, a missing check) and is verified like a P2.
DEFERRABLE_P3_CLASSES = ("performance", "test-weakness", "doc-drift", "duplication",
                         "maintainability")
PATH_CONTAINMENT_TIERS = ("STANDARD", "DEEP")
#: Verdict in an L2.5 file, and the count flag that tallies it. A finding passed on unverified
#: is written DEFERRED in the file and counted with `--unverified`.
COUNT_OF = {
    "CONFIRMED": "confirmed", "FALSE_POSITIVE": "fp", "UNCERTAIN": "uncertain",
    "DUPLICATE": "duplicate", "DEFERRED": "unverified", "STALE": "stale",
    "PRIOR_FP": "prior_fp",
}
VERDICTS = tuple(COUNT_OF)


class ShapeError(ValueError):
    """A layer file whose shape, or whose agreement with its counts, is wrong."""


def _ids(rows: list, layer: str) -> list[str]:
    ids: list[str] = []
    for n, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ShapeError(f'{layer} entry {n} needs a non-empty string "id"')
        ids.append(row["id"])
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ShapeError(f"{layer} names {', '.join(dupes)} more than once; ids are unique")
    return ids


def l2_findings(data, unique: int) -> list:
    """The consolidated findings: one object per unique finding, each with an id and a priority."""
    if not isinstance(data, list):
        raise ShapeError("L2's file must be a JSON array of finding objects")
    _ids(data, "L2")
    for row in data:
        if row.get("priority") not in PRIORITIES:
            raise ShapeError(f'L2 finding {row["id"]} needs "priority" set to P1, P2 or P3')
    if len(data) != unique:
        raise ShapeError(f"L2's file holds {len(data)} findings but --unique is {unique}")
    return data


def l2_defect_classes(data: list, tier: str | None = None) -> None:
    """Every L2 finding names one of DEFECT_CLASSES, `other` says why, and, when `tier` is given,
    `path-containment` needs one of PATH_CONTAINMENT_TIERS.

    Checked when L2 is recorded, not by `l2_findings`: that one also re-reads the L2 a run stored
    earlier, and a run that recorded L2 before this rule existed must still be able to finish.
    """
    for row in data:
        if row.get("defect_class") not in DEFECT_CLASSES:
            raise ShapeError(
                f'L2 finding {row["id"]} needs "defect_class" set to one of '
                f'{", ".join(DEFECT_CLASSES)} (audit-fix.md, "Defect classes"); '
                f'it has {row.get("defect_class")!r}'
            )
        if (row["defect_class"] == "path-containment" and tier is not None
                and tier not in PATH_CONTAINMENT_TIERS):
            raise ShapeError(
                f'L2 finding {row["id"]} requires STANDARD or DEEP for path-containment, and this '
                f'run is {tier}. Do not change its class or leave it out to pass: end this run '
                'with `python -m cca_checks pipeline abort --reason "<why>"` and tell the user '
                'about the finding, which needs the same code audited at STANDARD or DEEP'
            )
        reason = row.get("defect_class_reason")
        if row["defect_class"] == "other" and not (isinstance(reason, str) and reason.strip()):
            raise ShapeError(
                f'L2 finding {row["id"]} is defect_class "other" and needs a non-empty '
                '"defect_class_reason" saying why no class fits'
            )


def l2_places(data: list) -> None:
    """Every L2 finding names its place, which later layers read.

    Checked when L2 is recorded, like `l2_defect_classes` and for the same reason.
    """
    for row in data:
        file, line = row.get("file"), row.get("line")
        if (not isinstance(file, str) or not file.strip()
                or not isinstance(line, int) or isinstance(line, bool) or line < 0):
            raise ShapeError(
                f'L2 finding {row["id"]} needs "file", a path, and "line", an integer of 0 or '
                'more (0 for the whole file)'
            )


def l25_verdicts(data, counts: dict, l2_ids) -> dict[str, str]:
    """One verdict per L2 finding, tallying exactly to the recorded counts (id to verdict)."""
    if not isinstance(data, list):
        raise ShapeError('L2.5\'s file must be a JSON array of {"id", "verdict"} objects')
    _ids(data, "L2.5")
    known = set(l2_ids)
    tally = dict.fromkeys(VERDICTS, 0)
    verdicts: dict[str, str] = {}
    for row in data:
        verdict = row.get("verdict")
        if not isinstance(verdict, str) or verdict not in COUNT_OF:
            raise ShapeError(
                f"L2.5 entry {row['id']} has verdict {verdict!r}; expected one of "
                f"{', '.join(VERDICTS)}"
            )
        if row["id"] not in known:
            raise ShapeError(f"L2.5 gives a verdict for {row['id']}, which L2 did not record")
        tally[verdict] += 1
        verdicts[row["id"]] = verdict
    wrong = [
        f"--{COUNT_OF[v]} {counts.get(COUNT_OF[v], 0)} but {tally[v]} {v}"
        for v in VERDICTS if tally[v] != (counts.get(COUNT_OF[v]) or 0)
    ]
    if wrong:
        raise ShapeError("L2.5's file disagrees with its counts: " + "; ".join(wrong))
    return verdicts


def l3_plan(data, to_fix: int, deferred: int, l25: dict[str, str],
            queue: int | None = None) -> dict[str, list[str]]:
    """The fix plan: CONFIRMED ids to fix here, to defer, and to queue for a run each, disjoint,
    matching counts. `queue` is None for a run that has no queue, whose file may not name one."""
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), list) for k in ("to_fix", "deferred")
    ):
        raise ShapeError(
            'L3\'s file must be a JSON object with two arrays of finding ids, "to_fix" and '
            '"deferred"'
        )
    plan: dict[str, list[str]] = {}
    wanted = [("to_fix", to_fix), ("deferred", deferred)]
    if queue is not None:
        wanted.append(("queue", queue))
    for key, want in wanted:
        ids = data.get(key, [])
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ShapeError(f"L3 {key} must hold finding id strings")
        if len(set(ids)) != len(ids):
            raise ShapeError(f"L3 {key} names an id more than once")
        if len(ids) != want:
            raise ShapeError(
                f"L3's {key} lists {len(ids)} ids but --{key.replace('_', '-')} is {want}"
            )
        plan[key] = ids
    planned = [i for ids in plan.values() for i in ids]
    both = sorted({i for i in planned if planned.count(i) > 1})
    if both:
        raise ShapeError(f"L3 names {', '.join(both)} in more than one list")
    unconfirmed = [i for i in planned if l25.get(i) != "CONFIRMED"]
    if unconfirmed:
        raise ShapeError(f"L3 plans {', '.join(unconfirmed)}, which L2.5 did not confirm")
    return plan


def _l4_finding_ids(n: int, entry: dict) -> list[str]:
    """Every finding that L4 entry `n` names in any spelling, each once.

    A null spelling counts as absent, and so does a blank `finding` or `finding_id`; a blank id
    inside a list is refused.
    """
    ids = [entry[k] for k in ("finding", "finding_id") if entry.get(k) not in (None, "")]
    lists = [entry[k] for k in ("findings", "finding_ids") if entry.get(k) is not None]
    readable = all(isinstance(listed, list) for listed in lists)
    if readable:
        ids += [f for listed in lists for f in listed]
    if not readable or not all(isinstance(f, str) and f for f in ids):
        raise ShapeError(f'L4 entry {n} needs "findings" and "finding_ids" to be lists, and each '
                         'finding id a non-empty string')
    if not ids:
        raise ShapeError(f'L4 entry {n} names no finding ("finding", "finding_id", '
                         '"findings" or "finding_ids")')
    return list(dict.fromkeys(ids))


def l4_fixes(data) -> list[dict]:
    """The applied fixes as one entry per finding, each with `fix_id` and `finding`.

    Two shapes reach here. The canonical one is a JSON array of entries carrying `fix_id` and
    `finding` (or `finding_id`). Runs on 2026-10-21 to 2026-10-27, from both clients, stored an
    object instead: `{"fixes": [...]}`, whose entries are canonical or `{"id": "FIX-1",
    "findings": [...]}`, beside keys such as `parked` (`l4_parked`) that hold no applied fix.
    The ledger reader iterated that object as a list, found no entries, and every such run's
    fixes were lost as "no ledger rows could be built". Both shapes are read here, the second
    expanded to one entry per finding; anything else is refused, so it is refused at record time.

    A list of findings may also be spelt `finding_ids`. The fix id is never read as the finding:
    until 2026-12-05 an entry naming no finding was, and 24 ledger rows from runs of 2026-10-28 to
    2026-11-18 recorded a fix group (`FIX-005`) or a tests-only entry (`TESTS`) as a bug in place
    of the findings it fixed. An entry that uses several spellings answers every finding they name,
    each once.
    """
    entries = data.get("fixes") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ShapeError(
            'L4\'s file must be a JSON array of fix entries, or an object whose "fixes" is one'
        )
    out: list[dict] = []
    for n, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ShapeError(f"L4 entry {n} is not an object")
        fix_id = entry.get("fix_id") or entry.get("id")
        ids = _l4_finding_ids(n, entry)
        listed = any(entry.get(k) is not None for k in ("findings", "finding_ids"))
        if len(ids) > 1 or listed:
            base = {k: v for k, v in entry.items()
                    if k not in ("id", "findings", "finding_ids", "finding", "finding_id")}
            out.extend({**base, "fix_id": fix_id, "finding": f} for f in ids)
            continue
        named = {"finding": ids[0]} if fix_id is None else {"fix_id": fix_id, "finding": ids[0]}
        out.append({**entry, **named})
    return out


def l4_parked(data) -> dict[str, str]:
    """The planned findings an L4 file declares parked instead of fixed, each with its reason."""
    rows = data.get("parked", []) if isinstance(data, dict) else []
    if not isinstance(rows, list) or not all(
            isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k].strip()
                                        for k in ("finding", "reason")) for r in rows) \
            or len({r["finding"] for r in rows}) != len(rows):
        raise ShapeError('L4\'s "parked" must be an array of {"finding": "<id>", "reason": "<why '
                         'it is not fixed>"} objects, neither value blank and each finding once')
    return {r["finding"]: r["reason"].strip() for r in rows}


FA_VERDICTS = ("CONFIRMED", "FALSE_POSITIVE", "UNCERTAIN", "RESOLVED", "OUT_OF_SCOPE")
_FA_ID = re.compile(r"FA-([1-9][0-9]*)-[1-9][0-9]*")
_FA_TEXT = ("fix_id", "finding", "file", "claim")


def _l54_finding(n: int, row, pass_no: int, seen: set[str]) -> None:
    """Refuse entry `n` of pass `pass_no` unless it is a well formed finding; adds its id to
    `seen`."""
    if not isinstance(row, dict):
        raise ShapeError(f"L5.4 finding {n} must be an object")
    fa_id = row.get("id")
    match = _FA_ID.fullmatch(fa_id) if isinstance(fa_id, str) else None
    if not match or int(match.group(1)) != pass_no:
        raise ShapeError(f'L5.4 finding {n} needs an id of the form "FA-{pass_no}-<n>"')
    if row["id"] in seen:
        raise ShapeError(f"L5.4 names {row['id']} more than once")
    seen.add(row["id"])
    for key in _FA_TEXT:
        if not isinstance(row.get(key), str) or not row[key]:
            raise ShapeError(f'L5.4 {row["id"]} needs a non-empty string "{key}"')
    if row.get("priority") not in PRIORITIES:
        raise ShapeError(f'L5.4 {row["id"]} priority must be one of {", ".join(PRIORITIES)}')
    if row.get("verdict") not in FA_VERDICTS:
        raise ShapeError(f'L5.4 {row["id"]} verdict must be one of {", ".join(FA_VERDICTS)}')
    if row["verdict"] == "RESOLVED":
        # The re-verified finding has a new id; this names the one it clears.
        resolves = row.get("resolves")
        target = _FA_ID.fullmatch(resolves) if isinstance(resolves, str) else None
        if not target or int(target.group(1)) >= pass_no:
            raise ShapeError(f'L5.4 {row["id"]} is RESOLVED and needs "resolves", the id of '
                             "the earlier pass's finding it re-verified")
    line = row.get("line")
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        raise ShapeError(f'L5.4 {row["id"]} needs an integer "line" of 1 or more')


def l54_audit(data) -> dict:
    """The fix audit verdict file: its pass, the tree and hunks audited, and one entry per
    finding."""
    if not isinstance(data, dict):
        raise ShapeError("L5.4's file must be a JSON object")
    pass_no = data.get("pass")
    if not isinstance(pass_no, int) or isinstance(pass_no, bool) or pass_no < 1:
        raise ShapeError('L5.4 needs an integer "pass" of 1 or more')
    if not isinstance(data.get("audited_tree"), str) or not data["audited_tree"]:
        raise ShapeError('L5.4 needs a non-empty string "audited_tree"')
    hunks = data.get("hunks")
    if (not isinstance(hunks, list) or not all(isinstance(h, str) and h for h in hunks)
            or len(set(hunks)) != len(hunks)):
        raise ShapeError('L5.4 "hunks" must be an array of unique non-empty hunk id strings')
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise ShapeError('L5.4 needs a "findings" array')
    seen: set[str] = set()
    for n, row in enumerate(findings):
        _l54_finding(n, row, pass_no, seen)
    return data
