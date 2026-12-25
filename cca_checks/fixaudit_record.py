"""Bookkeeping for the fix audit layer L5.4: the repair journal, the side ledger of verdicts,
and the `fixaudit` commands that check the fixes and record L5.4.

Both files are append-only, like the disposition ledger: a line is never rewritten. The journal
lives in the run's directory and is what makes the 3-cycle repair cap a rule the code enforces,
not one the agent is trusted to count. The side ledger is a separate file because fix audit
verdicts reuse the words CONFIRMED and FALSE_POSITIVE, and the disposition ledger's readers
would tally them as L2.5 dispositions.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import sys

from . import fixaudit, layer_outputs, pipeline_state
from .bugs.gitread import GitError

JOURNAL = "fixaudit-journal.jsonl"
LEDGER = pathlib.Path(".claude/audits/FIXAUDIT_LEDGER.jsonl")
#: A finding that stays CONFIRMED through this many repair cycles is parked, not retried.
CAP = 3
#: A finding the first run parked at CAP gets this many more cycles in the deferred run that
#: retries it with the brief of its attempts; past that it is left to a human.
CARRIED_CAP = 1


def _append(path: pathlib.Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = False
    if path.exists() and path.stat().st_size:
        with path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            torn = handle.read(1) != b"\n"
    with path.open("ab", buffering=0) as handle:
        if torn:  # a crash left half a line; the next row must not join it
            handle.write(b"\n")
        for row in rows:
            handle.write((json.dumps(row, sort_keys=True) + "\n").encode("utf-8"))


def _journal_path(root: pathlib.Path, run_id: str) -> pathlib.Path:
    return root / ".claude" / "audits" / "runs" / run_id / JOURNAL


def _rows(root: pathlib.Path, run_id: str) -> list[dict]:
    """The journal rows. A malformed line raises: skipping it could hide a CONFIRMED cycle and
    let a finding past the cap, so the run stops and the line is repaired by hand."""
    path = _journal_path(root, run_id)
    if not path.exists():
        return []
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} line {number} is not valid JSON ({exc.msg})") from exc
    return rows


def journal(root: pathlib.Path, run_id: str, *, finding: str, fix_id: str, pass_no: int,
            verdict: str, reason: str) -> None:
    """Append one fix audit outcome for `finding`, the original finding the fix answered."""
    _append(_journal_path(root, run_id), [{
        "finding": finding, "fix_id": fix_id, "pass": pass_no, "verdict": verdict,
        "reason": reason,
    }])


def cycles(root: pathlib.Path, run_id: str) -> dict[str, int]:
    """Per original finding, how many fix audit passes confirmed a defect in its fix: the larger
    of its CONFIRMED journal rows and the distinct audited trees of kept passes holding a
    CONFIRMED finding about it, of any priority. The agent writes the journal; `record` keeps
    the passes, so a run that never journals still reaches the cap."""
    counts: dict[str, int] = {}
    for row in _rows(root, run_id):
        if row.get("verdict") == "CONFIRMED":
            counts[row["finding"]] = counts.get(row["finding"], 0) + 1
    trees: dict[str, set[str]] = {}
    for p in fixaudit.kept_passes(root, run_id).values():
        for row in p["findings"]:
            if _blocking(row):
                trees.setdefault(row["finding"], set()).add(p["audited_tree"])
    for finding, seen in trees.items():
        counts[finding] = max(counts.get(finding, 0), len(seen))
    return counts


def caps(root: pathlib.Path, run_id: str) -> dict[str, int]:
    """The cap of each finding that does not have the full CAP: one parked at the cap before,
    whose count would otherwise start again at zero. A deferred run reads them from its parent's
    summary, a fix run from its queue entry."""
    from . import deferred, fix_queue
    state = pipeline_state.load(root)
    if state is None or state.run_id != run_id or not state.parent:
        return {}
    if state.mode == "FIX":
        entry = fix_queue.entry_of(fix_queue.required(root, state.parent), str(state.finding))
        return {entry["id"]: CARRIED_CAP} if entry["attempts"] else {}
    if state.mode != "DEFERRED":
        return {}
    summaries, _ = deferred.load_summaries(root)
    parent = next((s for s in summaries if s["run_id"] == state.parent), {})
    return dict.fromkeys(parent.get("prior_attempts", {}), CARRIED_CAP)


def parked(root: pathlib.Path, run_id: str) -> set[str]:
    """Findings that reached their cap, plus any the journal parks outright."""
    cap = caps(root, run_id)
    held = {finding for finding, n in cycles(root, run_id).items() if n >= cap.get(finding, CAP)}
    return held | {row["finding"] for row in _rows(root, run_id) if row.get("verdict") == "PARKED"}


def append_verdicts(root: pathlib.Path, run_id: str, audit: dict) -> int:
    """Append one side ledger row per finding of a checked L5.4 file; return how many."""
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    rows = [{**finding, "run_id": run_id, "layer": "L5.4", "pass": audit["pass"], "ts": ts}
            for finding in audit["findings"]]
    _append(root / LEDGER, rows)
    return len(rows)


AUDIT = pathlib.Path(".claude/audits/out/L5.4.json")
SIBLINGS = pathlib.Path(".claude/audits/out/L5.4-siblings.json")
#: The run's backlog: the fix audit findings outside the lines the run changed, kept out of the
#: fix loop and out of the deferred pool, and listed in the final report.
BACKLOG = "fixaudit-backlog.json"
#: The repair of a confirmed fix audit finding of these priorities is a behaviour fix and owes a
#: Step 5.6 red proof; a P3 repair is fixed in the run all the same, without one.
PROOF_PRIORITIES = ("P1", "P2")


def _blocking(row: dict) -> bool:
    """A kept fix audit row that blocks L5.4 until resolved or parked, and counts toward the
    cap. Every CONFIRMED row does: `_pass_reasons` admits one only on a line the run changed,
    and such a finding is fixed in the run, never deferred."""
    return row["verdict"] == "CONFIRMED"


def _owes_proof(row: dict) -> bool:
    """A kept fix audit row whose repair owes a Step 5.6 proof while its fix is in the tree."""
    return _blocking(row) and row["priority"] in PROOF_PRIORITIES


def backlog(root: pathlib.Path, run_id: str) -> list[dict]:
    """The OUT_OF_SCOPE rows of the run's kept passes: findings outside the lines the run
    changed, each with its pass, file and line."""
    keys = ("id", "fix_id", "finding", "priority", "file", "line", "claim")
    return [{**{k: row[k] for k in keys}, "pass": k_pass}
            for k_pass, p in fixaudit.kept_passes(root, run_id).items()
            for row in p["findings"] if row["verdict"] == "OUT_OF_SCOPE"]


def sibling_backlog(report: dict, fixes: list[dict]) -> list[dict]:
    """The sites the sweep found only from a sibling fix (hop 2), each with the hop 1 site it
    was found from: the sweep stops at one hop, so they are left to the backlog, unverified."""
    finding = {f["fix_id"]: f["finding"] for f in fixes}
    hop1 = {s["hit_id"]: s for s in report["siblings"]["sites"]["hop1"]}
    rows = []
    for site in report["siblings"]["beyond"]:
        via = hop1.get(site["origin"], {"path": "?", "text": site["origin"]})
        rows.append({"id": site["hit_id"], "fix_id": site["fix_id"],
                     "finding": finding.get(site["fix_id"]), "file": site["path"],
                     "line": site["line"], "hop": 2, "pattern": site["pattern"],
                     "reason": f"hop 2: found by {site['pattern']!r} from the sibling fix at "
                               f"{via['path']} ({via['text']}); the sibling sweep stops at one "
                               "hop"})
    return rows

JOURNAL_VERDICTS = (*layer_outputs.FA_VERDICTS, "PARKED")
#: The kept passes whose verdicts reached the side ledger, so a retry appends none twice.
APPENDED = "fixaudit-appended.json"


def _dispositions(root: pathlib.Path, run_id: str) -> tuple[dict, list[str]]:
    """The sibling dispositions file (none written means none given), or why it is unusable.

    It must name the open run: hit ids are the same in every run and the file sits at one path,
    so a file an earlier run left would otherwise clear this run's hits.
    """
    path = root / SIBLINGS
    if not path.exists():
        return {}, []
    name = SIBLINGS.as_posix()
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        return {}, [f"{name} is not readable JSON ({exc})"]
    if not isinstance(data, dict):
        return {}, [f'{name} must be an object with "run_id", "hits" and "skipped"']
    if "run_id" not in data:
        return {}, [f'{name} has no "run_id": give this run\'s, {run_id}']
    if data["run_id"] != run_id:
        return {}, [f"{name} is for run {data['run_id']!r}, not this run {run_id}: "
                    "write this run's dispositions"]
    hits, skipped = data.get("hits", {}), data.get("skipped", {})
    if not isinstance(hits, dict) or not all(isinstance(v, dict) for v in hits.values()):
        return {}, [f'{name} "hits" must map each hit id to {{"disposition", "reason"}}']
    if not isinstance(skipped, dict) or not all(isinstance(v, str) for v in skipped.values()):
        return {}, [f'{name} "skipped" must map each skipped path to its reason']
    return data, []


def _audit_file(root: pathlib.Path, rel: pathlib.Path) -> tuple[dict | None, str | None]:
    """The checked verdict file, or why it cannot be used."""
    path = root / rel
    if not pipeline_state.core._inside(str(path), str(root / pipeline_state.core.EXCLUDED)):
        # Anywhere else it is part of the tree, so writing it would change what was audited.
        return None, f"the L5.4 verdict file {rel} must lie under .claude/audits/"
    if not path.is_file():
        return None, (f"no L5.4 verdict file at {rel}: on STANDARD and DEEP the fix hunks are "
                      "audited, verified and written there before L5.4 is recorded")
    try:
        return layer_outputs.l54_audit(json.loads(path.read_bytes())), None
    except (OSError, ValueError) as exc:  # ShapeError is a ValueError
        return None, f"the L5.4 verdict file {rel} is unusable: {exc}"


def _pass_reasons(data: dict, passes: dict[int, dict], report: dict, fixes: list[dict]
                  ) -> tuple[list[str], bool]:
    """Why the verdict file cannot stand as the run's latest pass, and whether it is a new pass
    (False for a pass already kept and sent again, which was checked when it was kept)."""
    k, latest = data["pass"], max(passes, default=0)
    reasons = []
    if data["audited_tree"] != report["tree"]:
        reasons.append(f"L5.4 pass {k} audited tree {data['audited_tree']}, not the current "
                       f"{report['tree']}: audit the report `fixaudit check` writes at this tree")
    if passes.get(k) == data:
        return reasons, False
    if k != latest + 1:
        # A kept pass is never replaced: the next pass's delta and RESOLVED rows point at it.
        return reasons + [f"L5.4 is numbered pass {k}, but the last kept pass is {latest}: "
                          f"number it {latest + 1}"], True
    missing = [h["id"] for h in report["delta_hunks"] if h["id"] not in data["hunks"]]
    if missing:
        reasons.append(f"L5.4 pass {k} does not cover the changed hunks {', '.join(missing)}")
    pairs = {(f["fix_id"], f["finding"]) for f in fixes}
    for row in data["findings"]:
        if (row["fix_id"], row["finding"]) not in pairs:
            # The cap and the revert are found through this pair; a wrong one escapes both.
            reasons.append(f"{row['id']} names fix {row['fix_id']} for finding {row['finding']}, "
                           "which L4 does not have")
        # The revert check compares this file with the diff's paths, so a second spelling of
        # one file, or a file the diff does not touch, would read as reverted.
        if not fixaudit.canonical(row["file"]):
            reasons.append(f"{row['id']} file {row['file']!r} is not a repo-relative POSIX path "
                           "as the fix diff spells it")
        elif _blocking(row) and not fixaudit.in_run_diff(report, row["file"], row["line"]):
            # Outside the run's own lines a finding would never leave the loop: each repair
            # touches more old code, and the next pass audits that too.
            reasons.append(f"{row['id']} is a confirmed {row['priority']} at {row['file']}:"
                           f"{row['line']}, outside the lines this run changed: verify it "
                           "OUT_OF_SCOPE, which sends it to the run's backlog")
        if row["verdict"] != "RESOLVED":
            continue
        p = int(row["resolves"].split("-")[1])
        target = next((f for f in passes.get(p, {}).get("findings", [])
                       if f["id"] == row["resolves"]), None)
        if target is None or target["verdict"] != "CONFIRMED":
            reasons.append(f"{row['id']} resolves {row['resolves']}, which no kept pass confirmed")
        elif target["fix_id"] != row["fix_id"]:
            reasons.append(f"{row['id']} is about {row['fix_id']}, but {row['resolves']} is about "
                           f"{target['fix_id']}")
        elif passes[p]["audited_tree"] == data["audited_tree"]:
            reasons.append(f"{row['id']} resolves {row['resolves']} at the tree pass {p} "
                           "audited: nothing was edited since, so nothing was fixed")
    return reasons, True


def _changed(report: dict) -> set[str]:
    """Every path the current fix diff touches, a skipped binary or non-UTF-8 file included."""
    return ({h["path"] for h in report["hunks"]}
            | {h["old_path"] for h in report["hunks"] if h["old_path"]} | set(report["skipped"]))


def _reverted(row: dict, fixes: list[dict], changed: set[str]) -> bool:
    """True when no file of the fix that introduced `row`, nor the finding's own file, differs
    from prefix_tree. File level, shared files included: code cannot tell which fix made a
    shared file's hunks, so a hunk left in one means the fix may still be there."""
    files = {p for f in fixes if f["fix_id"] == row["fix_id"] for p in f["files"]}
    return not (files | {row["file"]}) & changed


def _unresolved(passes: dict[int, dict], held: set[str], fixes: list[dict],
                changed: set[str]) -> list[str]:
    """A confirmed finding, of any priority, blocks until a later pass resolves it, or until
    its finding is parked at the cap and its fix reverted; a parked finding blocks until every
    fix of it is reverted, except in a file a live fix also lists, which may keep hunks once the
    parked rows are resolved: no run commits a fix with a known bug in it."""
    cleared = {row["resolves"] for p in passes.values() for row in p["findings"]
               if row["verdict"] == "RESOLVED"}
    out = []
    covered: set[str] = set()
    for k, p in passes.items():
        for row in p["findings"]:
            if not _blocking(row) or row["id"] in cleared:
                continue
            what = f"{row['id']} ({row['priority']}, {row['fix_id']})"
            if row["finding"] not in held:
                out.append(f"{what} was confirmed in pass {k} and is unresolved: fix it and have "
                           "the next pass re-verify it RESOLVED")
            elif not _reverted(row, fixes, changed):
                out.append(f"{what}: {row['finding']} is parked, but {row['fix_id']} is still in "
                           "the tree; revert that fix whole")
                covered.add(row["fix_id"])
    # Parking acts on the original finding: every fix of it leaves the tree, a fix whose rows a
    # later pass resolved included. A file a live fix also lists is left to the rows above.
    live = {p for f in fixes if f["finding"] not in held for p in f["files"]}
    for f in fixes:
        if f["finding"] not in held or f["fix_id"] in covered:
            continue
        left = sorted((set(f["files"]) - live) & changed)
        if left:
            out.append(f"{f['finding']} is parked, but {f['fix_id']} is still in the tree "
                       f"({', '.join(left)}); revert every fix of {f['finding']} whole")
    return out


def owed_proofs(root: pathlib.Path, state) -> list[str]:
    """Ids of the confirmed P1 and P2 fix audit rows whose repair needs a Step 5.6 proof: every
    such row of a kept pass whose fix is still in the tree (`_reverted` does not hold). Decided
    from the tree, never from parking: a journal row can name a finding parked while its fix
    stays, and a parked fix may keep hunks in a file a live fix also lists."""
    passes = fixaudit.kept_passes(root, state.run_id)
    if not passes:
        return []
    tree = pipeline_state.current_tree(state, root)
    if tree is None:
        raise ValueError("the working tree could not be fingerprinted (git missing from PATH, "
                         "or timed out), so no fix audit repair can be shown reverted")
    report = fixaudit.build_report(root, state, tree)
    fixes = fixaudit.stored_fixes(root, state)
    changed = _changed(report)
    return sorted({row["id"] for p in passes.values() for row in p["findings"]
                   if _owes_proof(row) and not _reverted(row, fixes, changed)})


def _evaluate(root: pathlib.Path, state, audit: pathlib.Path | None
              ) -> tuple[list[str], dict | None, dict | None]:
    """(reasons, a new pass to keep, the report rebuilt at the current tree).

    The checks run on a fresh report, so an L4 field added after `fixaudit check` counts; the
    stored one only has to be current. A new pass is kept when every check holds except the
    resolution of its confirmed findings, because the next pass is measured from it.
    """
    tree = pipeline_state.current_tree(state, root)
    if tree is None:
        return ["the working tree could not be fingerprinted (git missing from PATH, or timed "
                "out), so L5.4 could never be shown current"], None, None
    reasons = []
    stored = _journal_path(root, state.run_id).with_name(fixaudit.REPORT)
    if not stored.is_file():
        reasons.append(f"no {fixaudit.REPORT} in this run: "
                       "run `python -m cca_checks fixaudit check`")
    elif json.loads(stored.read_bytes()).get("tree") != tree:
        reasons.append(f"{fixaudit.REPORT} is stale: the tree changed since `fixaudit check`; "
                       "run it again and audit that report")
    report = fixaudit.build_report(root, state, tree)
    fixes = fixaudit.stored_fixes(root, state)
    dispositions, bad = _dispositions(root, state.run_id)
    reasons += bad
    for hit in report["siblings"]["hits"]:
        reasons += [f"{hit['fix_id']}: sibling {hit['path']}:{hit['line']}: {why}"
                    for why in fixaudit.check_dispositions([hit], dispositions.get("hits", {}))]
    # A sibling fix starts no sweep of its own, so a site found from one is not this run's.
    reasons += [f"{site['hit_id']}: {site['path']} ({site['text']}) is a hop 2 site, found from "
                "a sibling fix, and the fixes edit it: the sibling sweep stops at one hop, so "
                "restore that line; the site goes to the run's backlog"
                for site in report["siblings"]["past_hop"]]
    # No check and no auditor reads a skipped edit, so a person must say why it needs none.
    acknowledged = dispositions.get("skipped", {})
    reasons += [f'{p} is skipped (a binary file, or a hunk holding U+FFFD; its other hunks are '
                f'still audited), so nothing audits that edit: give a reason under "skipped" in '
                f'{SIBLINGS.as_posix()}'
                for p in report["skipped"]
                if not fixaudit.is_test_path(p) and not acknowledged.get(p, "").strip()]
    reasons += fixaudit.failure_test_reasons(report["mechanisms"], fixes, root)
    reasons += [f"{s['fix_id']}: {s['lines']:g} changed lines, over {fixaudit.SIZE_THRESHOLD}; "
                "give size_reason in L4"
                for s in report["sizes"] if s["over"] and not s["has_reason"]]
    if state.tier in pipeline_state.core.LIGHT_TIERS:
        if audit is not None:
            reasons.append(f"a {state.tier} run has no auditor pass: record L5.4 without --audit")
        return reasons, None, report
    passes = fixaudit.kept_passes(root, state.run_id)
    # A fix a kept pass names must stay in L4, reverted or parked: its files are how the
    # revert check, here and at Step 5.6, shows that its repair left the tree.
    listed = {(f["fix_id"], f["finding"]) for f in fixes}
    named = {(row["fix_id"], row["finding"]) for p in passes.values() for row in p["findings"]}
    reasons += [f"{fix} ({finding}) is named by a kept pass but L4 no longer lists it: list it "
                "again with its files, reverted or parked, then record L4, Step 5 and this step"
                for fix, finding in sorted(named - listed)]
    held = parked(root, state.run_id)
    changed = _changed(report)
    data, why = _audit_file(root, audit or AUDIT)
    if data is None:
        return reasons + [str(why)] + _unresolved(passes, held, fixes, changed), None, report
    file_reasons, new = _pass_reasons(data, passes, report, fixes)
    keep = data if new and not file_reasons and not reasons else None
    considered = passes if file_reasons else {**passes, data["pass"]: data}
    return (reasons + file_reasons + _unresolved(considered, held, fixes, changed),
            keep, report)


def record_reasons(root: pathlib.Path, state, audit: pathlib.Path | None = None) -> list[str]:
    """Why L5.4 cannot be recorded now; empty when it can. Writes nothing."""
    return _evaluate(root, state, audit)[0]


def record(root: pathlib.Path, audit: pathlib.Path | None = None) -> list[str]:
    """Record L5.4 through the gate when every condition holds; otherwise return why not.

    Writes in an order a retry survives: a new pass's file is kept first (even when its
    confirmed findings then refuse the record), and the side ledger gets each kept pass's rows
    once, only after the gate recorded L5.4, so a refused record appends nothing.
    """
    state = pipeline_state.load(root)
    if state is None:
        return ["no CCA run is open"]
    reasons, keep, report = _evaluate(root, state, audit)
    if keep is not None:
        # pinned first, so no kept pass names a tree `git gc` may prune
        pipeline_state.pin_tree(state, f"pass-{keep['pass']}", keep["audited_tree"], root)
        pipeline_state._store_run_file(state, fixaudit.PASS_FILE.format(keep["pass"]), keep, root)
    if reasons:
        return reasons
    assert report is not None  # a None report always comes with a reason
    if (root / SIBLINGS).exists():
        pipeline_state._store_run_file(state, SIBLINGS.name,
                                       _dispositions(root, state.run_id)[0], root)
    passes = fixaudit.kept_passes(root, state.run_id)
    # The run's own record of what reached the shared ledger: reading that ledger instead
    # would let one bad line from any run block this one.
    appended_path = _journal_path(root, state.run_id).with_name(APPENDED)
    try:
        appended = json.loads(appended_path.read_bytes()) if appended_path.exists() else []
    except ValueError as exc:  # a refusal with its reason, before the gate records
        return [f"{APPENDED} is not valid JSON ({exc}); repair it"]
    if not isinstance(appended, list) or not all(
            isinstance(k, int) and not isinstance(k, bool) for k in appended):
        # Checked before the gate records, so a damaged marker cannot leave L5.4 recorded with
        # its passes' rows lost or appended twice.
        return [f"{APPENDED} must hold a list of the pass numbers already appended; repair it"]
    checks = (f"{len(report['siblings']['hits'])} sibling hits disposed, "
              f"{len(report['mechanisms'])} mechanism flags")
    light = state.tier in pipeline_state.core.LIGHT_TIERS
    detail = f"{state.tier} checks: {checks}" if light else \
        f"pass {max(passes)}: {checks}, {sum(len(p['findings']) for p in passes.values())} findings"
    pipeline_state.record("L5.4", detail=detail, source="tool", root=root, tree=report["tree"])
    pipeline_state._store_run_file(
        state, BACKLOG, backlog(root, state.run_id)
        + sibling_backlog(report, fixaudit.stored_fixes(root, state)), root)
    for k, p in passes.items():
        if k in appended:
            continue
        append_verdicts(root, state.run_id, p)
        appended.append(k)
        pipeline_state._store_run_file(state, APPENDED, appended, root)
    return []


def _journal_cli(root: pathlib.Path, state, a: argparse.Namespace) -> list[str]:
    """Validate one journal row at the boundary (`journal` checks nothing), then append it."""
    reasons = []
    if a.verdict not in JOURNAL_VERDICTS:
        reasons.append(f"--verdict {a.verdict!r} is not one of {', '.join(JOURNAL_VERDICTS)}")
    kept = fixaudit.kept_passes(root, state.run_id)
    if a.pass_no not in kept:
        reasons.append(f"--pass {a.pass_no} is not a kept pass (kept: "
                       f"{', '.join(map(str, kept)) or 'none'}); `fixaudit record` keeps a pass")
    if not any(f["finding"] == a.finding and f["fix_id"] == a.fix_id
               for f in fixaudit.stored_fixes(root, state)):
        # The cap counts per original finding: a misspelt one would never reach it.
        reasons.append(f"L4 has no fix {a.fix_id} for finding {a.finding}")
    # The cap counts CONFIRMED rows, so each must be a real cycle: one per finding and pass,
    # and only for a pass that confirmed a defect in that fix.
    rows = _rows(root, state.run_id)
    if any(r["finding"] == a.finding and r["pass"] == a.pass_no for r in rows):
        reasons.append(f"the journal already has a row for {a.finding} in pass {a.pass_no}")
    # Three cycles mean three repair attempts: a pass at a tree an earlier CONFIRMED pass of
    # this finding already audited saw no new repair.
    tried = {kept[r["pass"]]["audited_tree"] for r in rows
             if r["finding"] == a.finding and r["verdict"] == "CONFIRMED" and r["pass"] in kept}
    if a.verdict == "CONFIRMED" and a.pass_no in kept and kept[a.pass_no]["audited_tree"] in tried:
        reasons.append(f"pass {a.pass_no} audited the same tree as an earlier confirmed pass of "
                       f"{a.finding}; a cycle needs a repair in between")
    if a.verdict == "CONFIRMED" and not any(
            _blocking(f) and f["fix_id"] == a.fix_id
            for f in kept.get(a.pass_no, {}).get("findings", [])):
        reasons.append(f"pass {a.pass_no} confirmed no finding in {a.fix_id}")
    cap = caps(root, state.run_id).get(a.finding, CAP)
    if a.verdict == "PARKED" and cycles(root, state.run_id).get(a.finding, 0) < cap:
        reasons.append(f"{a.finding} is parked only after {cap} confirmed cycles; it has "
                       f"{cycles(root, state.run_id).get(a.finding, 0)}")
    if not a.reason.strip():
        reasons.append("--reason is empty")
    if reasons:
        return reasons
    journal(root, state.run_id, finding=a.finding, fix_id=a.fix_id, pass_no=a.pass_no,
            verdict=a.verdict, reason=a.reason)
    return []


def _run(a: argparse.Namespace, root: pathlib.Path) -> list[str]:
    if a.cmd == "record":
        reasons = record(root, None if a.audit is None else pathlib.Path(a.audit))
        if not reasons:
            print("L5.4 recorded")
        return reasons
    state = pipeline_state.load(root)
    if state is None:
        return ["no CCA run is open"]
    if a.cmd == "journal":
        return _journal_cli(root, state, a)
    report = fixaudit.check_report(root, state)
    print(json.dumps({
        "report": f".claude/audits/runs/{state.run_id}/{fixaudit.REPORT}", "tree": report["tree"],
        "sibling_hits": len(report["siblings"]["hits"]),
        "too_broad": len(report["siblings"]["too_broad"]),
        "beyond_hop": len(report["siblings"]["beyond"]),
        "mechanisms": len(report["mechanisms"]),
        "oversized": [s["fix_id"] for s in report["sizes"] if s["over"]],
        "skipped": report["skipped"],
        "auditors": report["auditors"], "delta_hunks": [h["id"] for h in report["delta_hunks"]],
    }))
    return []


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m cca_checks fixaudit",
                                description="the fix audit layer, L5.4")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="write the deterministic report, runs/<run_id>/fixaudit.json")
    j = sub.add_parser("journal", help="append one fix audit cycle to the run's journal")
    j.add_argument("--finding", required=True, help="the original finding the fix answered")
    j.add_argument("--fix-id", required=True)
    j.add_argument("--pass", dest="pass_no", type=int, required=True)
    j.add_argument("--verdict", required=True)
    j.add_argument("--reason", required=True)
    r = sub.add_parser("record", help="record L5.4 once every condition holds")
    r.add_argument("--audit", help=f"the verdict file, STANDARD and DEEP only (default {AUDIT})")
    for s in (c, j, r):
        s.add_argument("--root", default=".")
    a = p.parse_args(argv)
    try:
        reasons = _run(a, pathlib.Path(a.root))
    except (ValueError, GitError) as exc:
        # Every refusal below (FixAuditRefused, ShapeError, RecordRefused) is a ValueError,
        # and a refusal is a message and exit 2, not a traceback. A git that fails (a tree
        # pruned, a repository moved) is the same: the agent needs the reason, not a stack.
        reasons = [str(exc)]
    for reason in reasons:
        print(f"refused: {reason}", file=sys.stderr)
    return 2 if reasons else 0
