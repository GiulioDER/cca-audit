"""DOC-006: a wrong row of the disposition ledger is corrected by a later row, and every reader takes
only the rows left in force."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest
from conftest import _git as git
from conftest import append_ledger, batch_run, verdicts_output, write_output
from test_fix_runs import (
    closed_audit,
    edit,
    judged_again_after,
    plan,
    publish,
    refute_f2,
    start_fix,
)
from test_fix_runs import through_l26 as audit_through_l26
from test_fp_pipeline import POOL, fp_row
from test_l4_plan import answer, second
from test_match_fp import _gated_run
from test_start_tree import judge, owed_verdict

from cca_checks import deferred, disposition_ledger, run_close, run_record, run_start
from cca_checks import pipeline_state as ps
from cca_checks.bugs.fp_records import fp_rows
from cca_checks.bugs.ledgers import LoadReport, load_ledger, merge_runs
from cca_checks.disposition_ledger import HOW_TO_CORRECT
from cca_checks.plugin.tools import cca_scorecard, cca_tautology_check

HARNESS = Path(__file__).resolve().parents[1] / "benchmarks" / "harness" / "l1_precision.py"
_spec = importlib.util.spec_from_file_location("l1_precision_with_corrections", HARNESS)
assert _spec is not None and _spec.loader is not None
l1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(l1)

RUN = "r1"
WHY: dict[str, Any] = {"corrects": "a slip"}


@pytest.fixture
def repo(git_repo):
    (git_repo / "pool.py").write_text(POOL, encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-qm", "pool")
    return git_repo


def row(finding_id, verdict="CONFIRMED", **over):
    return {"ts": "2026-12-30T10:00:00+00:00", "run_id": RUN, "finding_id": finding_id,
            "auditor": "cca-bug-auditor", "category": "x", "priority": "P2", "verdict": verdict,
            "fix_id": None, **over}


def withdrawal(finding):
    return {"ts": "2026-12-30T11:00:00+00:00", "run_id": RUN, "finding_id": finding, **WHY}


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def append(repo, *rows):
    path = ps.ledger_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)


def record_l2(repo, findings):
    l2 = [{"id": i, "auditor": "cca-bug-auditor", "category": "x", "defect_class": "logic-error",
           "priority": "P2", "high_stakes": False, "file": "pool.py", "line": 2,
           "claim": f"{i} pops an empty pool"} for i in findings]
    run_record.record("L2", counts={"unique": len(l2)}, output=write_output(repo, l2), root=repo)


def through_l2(repo, *findings):
    """A STANDARD run opened with `--no-fix`, which may close after L2.6."""
    run_start.start("STANDARD", no_fix=True, run_id=RUN, root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    record_l2(repo, findings)


def record_l25(repo, **verdicts):
    """Record L2.5 with `verdicts`, F_1="CONFIRMED" for F-1."""
    given = list(verdicts.values())
    return run_record.record(
        "L2.5", root=repo,
        counts={"confirmed": given.count("CONFIRMED"), "fp": given.count("FALSE_POSITIVE"),
                "uncertain": given.count("UNCERTAIN"), "duplicate": 0},
        output=write_output(repo, [{"id": i.replace("_", "-"), "verdict": v}
                                   for i, v in verdicts.items()]))


def refusal(repo, **verdicts) -> str:
    with pytest.raises(ps.RecordRefused) as refused:
        record_l25(repo, **verdicts)
    return str(refused.value)


BOTH = {"F_1": "CONFIRMED", "F_2": "CONFIRMED"}
UNNAMED = {k: v for k, v in row("").items() if k != "finding_id"}


@pytest.mark.parametrize("rows, correction", [
    ([row("F-1", "UNCERTAIN"), row("F-2")], row("F-1", **WHY)),
    ([row("F-1"), row("F-1"), row("F-2")], row("F-1", **WHY)),
    ([row("F-1"), row("F-2"), row("F-9")], withdrawal("F-9")),
    ([row("F-1"), row("F-2"), UNNAMED], withdrawal(None)),
], ids=["wrong_verdict", "repeated", "unknown_finding", "no_finding_id"])
def test_a_slip_is_refused_then_accepted_after_its_correction(repo, rows, correction):
    """Invariant: a slip in the ledger is refused with how to correct it, and one appended
    correction is all `record L2.5` then needs.

    Red 2026-12-31, all four cases each time. With layer_checks.py of commit b771e47: the assertion
    on HOW_TO_CORRECT failed. With `pipeline_state._ledger` returning every row: L2.5 was still
    refused after the correction, "the disposition ledger holds 3 row(s) for run r1 but L2.5
    recorded 2 verdicts" (4 rows in the repeated case).
    """
    through_l2(repo, "F-1", "F-2")
    append(repo, *rows)
    assert HOW_TO_CORRECT in refusal(repo, **BOTH)
    append(repo, correction)
    assert "L2.5" in record_l25(repo, **BOTH).layers


def _total(held, judged):
    return (f"the disposition ledger holds {held} row(s) for run r1 but L2.5 recorded {judged} "
            "verdicts. Each verdict, PRIOR_FP included, has one row in "
            '.claude/audits/AUDITOR_SCORECARD.jsonl with "run_id": "r1", and a DEFERRED finding has '
            "none. ")


TOO_FEW = ("Append the missing row(s), or correct the counts and the L2.5 file if a finding was "
           "passed on unverified.")


@pytest.mark.parametrize("rows, told", [
    ([row("F-1"), row("F-1"), row("F-2"), row("F-2")],
     _total(4, 2) + "More than one row for F-1, F-2. " + HOW_TO_CORRECT),
    ([row("F-1"), row("F-2"), row(None), UNNAMED],
     _total(4, 2) + "2 row(s) with a finding_id that is missing, empty or not a string. "
     + HOW_TO_CORRECT),
    ([row("F-1"), row("F-2"), row("F-9")],
     _total(3, 2) + "Either a row is for a finding that got no verdict, or the counts are too low. "
     "If the counts are wrong, correct them and the L2.5 file. If a row is wrong, withdraw it. "
     + HOW_TO_CORRECT),
    ([row("F-1")], _total(1, 2) + TOO_FEW),
    ([row(None)],
     _total(1, 2) + "1 row(s) with a finding_id that is missing, empty or not a string. "
     + TOO_FEW + " " + HOW_TO_CORRECT),
], ids=["repeated", "unnamed", "nothing_named", "too_few", "too_few_and_unnamed"])
def test_the_totals_refusal_tells_too_few_rows_from_too_many(repo, rows, told):
    """Invariant: the refusal names the rows it can name, asks for a row only when one is missing,
    and says how to correct a row only when one may be wrong.

    Red 2026-12-31 with layer_checks.py of commit b771e47: all five cases failed at the comparison
    with `told`.
    """
    through_l2(repo, "F-1", "F-2")
    append(repo, *rows)
    assert refusal(repo, **BOTH) == told


@pytest.mark.parametrize("over", [
    {}, {"corrects": "  "}, {"corrects": 5},
], ids=["unmarked", "blank", "not_a_string"])
def test_a_row_that_is_no_correction_replaces_nothing(repo, over):
    """Invariant: a second row for a finding is refused unless it is marked as a correction.

    Red 2026-12-31 with any `corrects` that is not None taken as a correction in
    `disposition_ledger._corrects`: the cases blank and not_a_string failed with "DID NOT RAISE
    RecordRefused". The unmarked case stayed green: it is a control.
    """
    through_l2(repo, "F-1", "F-2")
    append(repo, row("F-1"), row("F-2"), row("F-1", **over))
    assert "More than one row for F-1. " in refusal(repo, **BOTH)


def test_a_verdict_row_that_holds_a_result_is_corrected_by_one_that_keeps_it(repo):
    """Invariant: a complete row with `corrects` replaces a verdict row whatever other keys the two
    hold.

    Red 2026-12-31 with a row that holds an outcome key never taken as a correction in
    `disposition_ledger._corrects`: L2.5 was still refused after the correction, "the disposition
    ledger holds 4 row(s) for run r1 but L2.5 recorded 2 verdicts".
    """
    held = row("F-1", result=None)
    through_l2(repo, "F-1", "F-2")
    append(repo, held, held, row("F-2"))
    assert "More than one row for F-1. " in refusal(repo, **BOTH)
    append(repo, {**held, **WHY})
    assert "L2.5" in record_l25(repo, **BOTH).layers


def test_a_row_without_its_finding_is_moved_to_it(repo):
    """Invariant: the refusal of a row whose finding_id is missing says how to give it the right one,
    and doing so is all `record L2.5` then needs.

    Red 2026-12-31 with the opening of that sentence changed in `HOW_TO_CORRECT`: the assertion on
    the sentence failed.
    """
    through_l2(repo, "F-1", "F-2")
    unnamed = {k: v for k, v in fp_row(repo, RUN, "F-2").items() if k != "finding_id"}
    append(repo, row("F-1"), unnamed)
    told = refusal(repo, F_1="CONFIRMED", F_2="FALSE_POSITIVE")
    assert "lacks finding_id" in told
    assert ("When the finding_id itself is wrong or missing, withdraw every row under it, then "
            "append a complete row for each finding those rows were for. ") in told
    append(repo, withdrawal(None), fp_row(repo, RUN, "F-2"))
    assert "L2.5" in record_l25(repo, F_1="CONFIRMED", F_2="FALSE_POSITIVE").layers


def test_a_correction_for_another_run_changes_nothing(repo):
    """Invariant: a correction reaches only the rows of its own run.

    Red 2026-12-31 with the run left out of the key in `disposition_ledger.withdrawn`: the assertion
    failed, the refusal said "holds 1 row(s) for run r1".
    """
    through_l2(repo, "F-1", "F-2")
    append(repo, row("F-1"), row("F-1"), row("F-2"), row("F-1", run_id="r2", **WHY))
    assert "holds 3 row(s) for run r1" in refusal(repo, **BOTH)


def test_a_false_positive_that_arrives_by_correction_needs_its_fields(repo):
    """Invariant: a corrected row is held to the rules of an ordinary FALSE_POSITIVE row.

    Red 2026-12-31 with `pipeline_state._ledger` returning every row: the assertion on "lacks file"
    failed, the refusal said "holds 2 row(s) for run r1 but L2.5 recorded 1 verdicts".
    """
    through_l2(repo, "F-1")
    append(repo, row("F-1"), row("F-1", "FALSE_POSITIVE", **WHY))
    told = refusal(repo, F_1="FALSE_POSITIVE")
    assert "FALSE_POSITIVE row F-1 lacks file" in told and told.endswith(HOW_TO_CORRECT)
    append(repo, fp_row(repo, RUN, "F-1", **WHY))
    assert "L2.5" in record_l25(repo, F_1="FALSE_POSITIVE").layers


def test_a_corrected_verdict_must_be_the_files(repo):
    """Invariant: a correction does not settle a finding against the L2.5 file.

    Red 2026-12-31 with `pipeline_state._ledger` returning every row: the assertion on F-1 failed,
    the refusal said "holds 4 row(s) for run r1 but L2.5 recorded 2 verdicts".
    """
    through_l2(repo, "F-1", "F-2")
    append(repo, row("F-1"), row("F-2", "UNCERTAIN"),
           row("F-1", "UNCERTAIN", **WHY), row("F-2", **WHY))
    told = refusal(repo, F_1="CONFIRMED", F_2="UNCERTAIN")
    assert "F-1 is CONFIRMED in the file but UNCERTAIN in its row" in told
    assert told.endswith(HOW_TO_CORRECT)


@pytest.mark.parametrize("lost, named", [
    (False, "is or follows a hunt (parent)"),
    (True, "it cannot be shown that this run does not follow a hunt"),
], ids=["hunt", "unknown_origin"])
def test_an_out_of_scope_row_a_run_cannot_have_is_told_how_to_correct_it(git_repo, lost, named):
    """Invariant: a refused `out_of_scope` row can be corrected in the open run, and the refusal
    says how; one that then gives a reason this run can have is accepted.

    Red 2026-12-31 with layer_checks.py of commit b771e47: both cases failed at the assertion on
    `named` and HOW_TO_CORRECT, on a refusal that did hold `named`.
    """
    judged_again_after(git_repo, "HUNT")
    if lost:
        (git_repo / ".claude/audits/runs/parent/summary.json").unlink()
    with pytest.raises(ps.RecordRefused) as refused:
        refute_f2(git_repo)
    assert named in str(refused.value) and str(refused.value).endswith(HOW_TO_CORRECT)
    given = json.loads(ps.ledger_path(git_repo).read_text(encoding="utf-8").splitlines()[-1])
    append(git_repo, {**given, "fp_reason": "not_real", **WHY})
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 1, "uncertain": 0, "duplicate": 0},
                      output=write_output(git_repo, [{"id": "F-2", "verdict": "FALSE_POSITIVE"}]),
                      root=git_repo)


def test_a_prior_fp_row_without_its_record_is_told_how_to_correct_it(git_repo):
    """Invariant: a PRIOR_FP row that names no record is refused with how to correct it, and its
    correction is accepted.

    Red 2026-12-31 with `repair` left empty in `false_positives._check_prior_fp`: the assertion on
    the end of the refusal failed.
    """
    started, record = _gated_run(git_repo)
    state = ps.load(git_repo)
    assert state is not None
    state.tier = "STANDARD"  # _gated_run opens a FAST run, which owes no ledger rows
    ps._write(state, git_repo)
    prior = row("F-1", "PRIOR_FP", run_id=started.run_id)
    append(git_repo, prior, row("F-2", run_id=started.run_id))

    def record_it():
        return run_record.record(
            "L2.5", root=git_repo, counts={"confirmed": 1, "fp": 0, "uncertain": 0,
                                           "duplicate": 0, "prior_fp": 1},
            output=write_output(git_repo, [
                {"id": "F-1", "verdict": "PRIOR_FP", "record_id": record},
                {"id": "F-2", "verdict": "CONFIRMED"}]))

    with pytest.raises(ps.RecordRefused, match="the PRIOR_FP ledger rows of F-1 need") as refused:
        record_it()
    assert str(refused.value).endswith(f"shows what it decides. {HOW_TO_CORRECT}")
    append(git_repo, {**prior, "prior_fp_record": record, **WHY})
    assert "L2.5" in record_it().layers


# After L2.5 is recorded


def through_l26(repo):
    through_l2(repo, "F-1", "F-2")
    append(repo, row("F-1"), row("F-2"))
    record_l25(repo, **BOTH)
    run_record.record("L2.6", detail="0 cells", source="tool", root=repo)


PUT_BACK = (
    "the verdict rows of this run in the disposition ledger are not the ones L2.5 was recorded "
    "with, so the ledger no longer says what this run settled. Put them back: append every row of "
    '.claude/audits/runs/r1/L2.5-ledger.json with "corrects": "<why>", and withdraw the rows of any '
    "finding that file does not hold (Step 2.5b)")
OR_ACCEPT = (
    ". If the change is right instead, correct the L2.5 file, record L2.5 again, then each later "
    "layer this run owes. If one of those records is refused, do what its refusal says; end the run "
    'with `python -m cca_checks pipeline abort --reason "<why>"` only when that cannot be done')
OR_START_AGAIN = (
    ". If the change is right instead and this run made no fix, correct the L2.5 file, record L2.5 "
    "again, then each later layer this run owes. If it made one, undo this run's own uncommitted "
    'edits, end the run with `python -m cca_checks pipeline abort --reason "<why>"`, tell the user '
    "of any commit it made, and start again (a fix run with `/audit-fix continue`)")
CHANGED = (f"this run is not complete: {PUT_BACK}{OR_ACCEPT}. Finish it, or retire it with "
           "`python -m cca_checks pipeline abort --reason`.")


@pytest.mark.parametrize("l4, ended, end", [
    (False, None, OR_ACCEPT),
    (True, None, OR_START_AGAIN),
    (False, {"as": "dropped", "reason": "stale"}, ""),
    (True, {"as": "blocked", "reason": "no safe fix"}, ""),
], ids=["before_l4", "after_l4", "ended", "ended_after_l4"])
def test_the_way_out_of_a_changed_ledger_fits_the_run(repo, l4, ended, end):
    """Invariant: a run told that its verdict rows changed is offered another verdict only while
    nothing it fixed can be lost, and none once its fix ended.

    Red 2026-12-31 with `state.ended` left out of the first condition in
    `pipeline_state._changed_ledger`: the case ended failed, the text ended in "cannot be done".
    With `"L4" not in state.layers` left out of it: the case after_l4 failed, with the same end.
    With `elif not state.ended:` made `else:`, the cases ended and ended_after_l4 failed, the text
    went on with `OR_START_AGAIN`. The case before_l4 has no red.
    """
    through_l26(repo)
    append(repo, row("F-1", "UNCERTAIN", **WHY))
    state = ps.load(repo)
    assert state is not None
    if l4:
        state.layers["L4"] = {**state.layers["L2.6"], "seq": state.seq + 1}
    state.ended = ended
    assert ps.outstanding(state, repo)[-1] == PUT_BACK + end


@pytest.mark.parametrize("change, also", [
    (lambda repo: append(repo, row("F-1", "UNCERTAIN", **WHY)), []),
    (lambda repo: ps.ledger_path(repo).write_text("", encoding="utf-8"), []),
    (lambda repo: append(repo, row("F-9")), [withdrawal("F-9")]),
], ids=["corrected", "emptied", "added"])
def test_verdict_rows_changed_after_l25_keep_the_run_open_until_put_back(repo, change, also):
    """Invariant: a run closes only over the verdict rows L2.5 was recorded with, and doing what the
    refusal says lets it close.

    Red 2026-12-31 with `pipeline_state.outstanding` leaving out what `_changed_ledger` says: all
    three cases failed with "DID NOT RAISE RecordRefused".
    """
    through_l26(repo)
    change(repo)
    with pytest.raises(ps.RecordRefused) as refused:
        run_close.close(root=repo)
    assert str(refused.value) == CHANGED
    kept = repo / ".claude/audits/runs/r1/L2.5-ledger.json"
    append(repo, *({**r, **WHY} for r in json.loads(kept.read_text(encoding="utf-8"))), *also)
    assert run_close.close(root=repo) is not None


def test_a_changed_verdict_closes_once_l25_is_recorded_again(repo):
    """Invariant: L2.5 recorded again over a corrected row is what the ledger is then held to.

    Red 2026-12-31 with `run_record._store_work` keeping the digest of no rows: `close` was refused,
    "the verdict rows of this run in the disposition ledger are not the ones L2.5 was recorded
    with".
    """
    through_l26(repo)
    append(repo, row("F-1", "UNCERTAIN", **WHY))
    record_l25(repo, F_1="UNCERTAIN", F_2="CONFIRMED")
    run_record.record("L2.6", detail="0 cells", source="tool", root=repo)
    assert run_close.close(root=repo) is not None


def test_an_l25_that_l2_outdated_is_not_compared(repo):
    """Invariant: once L2 is recorded again, L2.5 is owed again, and the run is not also told to put
    back the rows of the old one.

    Red 2026-12-31 with the comparison of the two `seq` taken out of
    `pipeline_state._changed_ledger`: the last assertion failed, `owed` held both reasons.
    """
    through_l26(repo)
    ps.ledger_path(repo).write_text("", encoding="utf-8")
    record_l2(repo, ["F-1", "F-2"])
    state = ps.load(repo)
    assert state is not None
    owed = ps.outstanding(state, repo)
    assert owed and not [r for r in owed if "the verdict rows of this run" in r]


def test_rows_another_run_appended_do_not_hold_this_one(repo):
    """Invariant: only the run's own verdict rows are compared with the ones L2.5 was recorded
    with.

    Red 2026-12-31 with `pipeline_state._run_verdicts` returning the verdict rows of every run:
    `close` was refused, "the verdict rows of this run in the disposition ledger are not the ones
    L2.5 was recorded with".
    """
    through_l26(repo)
    append(repo, row("F-1", "UNCERTAIN", run_id="r2"), row("F-7", run_id="r2"),
           row("F-1", run_id="r2", **WHY))
    assert run_close.close(root=repo) is not None


def test_a_run_an_older_version_recorded_is_not_compared(repo):
    """Invariant: a run whose L2.5 kept no digest of its verdict rows is not held to the ledger.

    Red 2026-12-31 with a missing digest compared like any other in
    `pipeline_state._changed_ledger`: `close` was refused, "the verdict rows of this run in the
    disposition ledger are not the ones L2.5 was recorded with".
    """
    through_l26(repo)
    path = ps.state_path(repo)
    state = json.loads(path.read_text(encoding="utf-8"))
    del state["layers"]["L2.5"]["ledger"]
    path.write_text(json.dumps(state), encoding="utf-8")
    (repo / ".claude/audits/runs/r1/L2.5-ledger.json").unlink()
    append(repo, row("F-1", "UNCERTAIN", **WHY))
    assert run_close.close(root=repo) is not None


def test_a_ledger_without_corrections_records_and_closes(repo):
    """Control, with no red proof: a run whose ledger holds no correction records and closes."""
    through_l26(repo)
    append(repo, {"run_id": RUN, "fix_id": "FIX-1", "result": "fixed"})
    assert run_close.close(root=repo) is not None


# A correction and the red proof of a fix


def record_fix(repo):
    """Record the fix of F-1 in app.py through L5.4."""
    run_record.record("L4", fixes=1, root=repo, output=write_output(repo, [
        {"fix_id": "FIX-1", "finding": "F-1", "files": ["app.py"], "sibling_patterns": [],
         "sibling_reason": "one site"}]))
    run_record.record("L5", detail="green", test_cmds=["python -m pytest -q"], root=repo)
    run_record.record("L5.4", detail="fix audit", source="tool", root=repo)


def claim_no_proof(repo, monkeypatch, capsys, *extra) -> str:
    """What `verify --no-proofs --record` prints when it is refused, L5.6 not recorded and the run
    held open for it."""
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert cca_tautology_check.main(["verify", "--no-proofs", *extra, "--record"]) == 2
    state = ps.load(repo)
    assert state is not None and "L5.6" not in state.layers
    with pytest.raises(ps.RecordRefused, match="L5.6 has no recorded verdict"):
        run_close.close(root=repo)
    return capsys.readouterr().err


CODE, PROSE = "y = 2\n", "# a note\n"
NO_LONGER = row("F-1", "UNCERTAIN", run_id="audit", **WHY)
INSTEAD = row("F-2", run_id="audit", **WHY)  # keeps the number of CONFIRMED rows L2.5 counted


@pytest.mark.parametrize("priority, change, rows, parked, told", [
    ("P2", CODE, [NO_LONGER], [], "holds 0 CONFIRMED row(s) for run audit but L2.5 confirmed 1"),
    ("P2", CODE, [NO_LONGER, INSTEAD], [], "FIX-1 change code and no proof names them"),
    ("P1", CODE, [NO_LONGER, INSTEAD], ["--parked", "1"],
     "FIX-1 change code and no proof names them"),
    ("P1", PROSE, [NO_LONGER, INSTEAD], [], "this run has 1 CONFIRMED P1 finding(s) to prove"),
], ids=["fewer_confirmed", "p2_code", "p1_code_said_parked", "p1_prose"])
def test_a_correction_after_the_fix_leaves_its_proof_owed(git_repo, monkeypatch, capsys, priority,
                                                         change, rows, parked, told):
    """Invariant: a ledger row corrected after L4 does not free the fix in the tree from its red
    proof, even when the number of CONFIRMED rows stays the one L2.5 recorded.

    Red 2026-12-31 with fewer CONFIRMED rows than L2.5 confirmed accepted in
    `owed_proofs.planned_p1`: the case fewer_confirmed failed at the assertion on `told`, the
    refusal was the one of a code fix without a proof.

    Red 2026-12-31 with the refusal under `if code:` in `cca_tautology_check._record` disabled: the
    cases p2_code and p1_code_said_parked failed, `verify` returned 0 for 2.

    Red 2026-12-31 with `planned_p1` counting only the P1 rows of the ledger: the case p1_prose
    failed, `verify` returned 0 for 2, and p1_code_said_parked failed at the assertion on `told`,
    "this run has 0 CONFIRMED P1 finding(s) to prove".
    """
    audit_through_l26(git_repo, [priority, "P2"], uncertain=1)
    batch_run(git_repo)
    plan(git_repo, to_fix=["F-1"])
    edit(git_repo, change)
    record_fix(git_repo)
    append(git_repo, *rows)
    assert told in claim_no_proof(git_repo, monkeypatch, capsys, *parked)


@pytest.mark.parametrize("priority, change, told", [
    ("P2", CODE, "FIX-1 change code and no proof names them"),
    ("P1", PROSE, "this run has 1 CONFIRMED P1 finding(s) to prove"),
], ids=["p2_code", "p1_prose"])
def test_a_correction_in_the_audits_rows_leaves_a_fix_runs_proof_owed(
        git_repo, monkeypatch, capsys, priority, change, told):
    """Invariant: a fix run whose verdict was carried over owes its red proof whatever a later row
    of its audit run says of the finding.

    Red 2026-12-31 with the refusal under `if code:` in `cca_tautology_check._record` disabled, the
    case p2_code failed; with `owed_proofs.planned_p1` counting only the P1 rows of the ledger, the
    case p1_prose failed. Each time `verify` returned 0 for 2.
    """
    publish(git_repo)
    closed_audit(git_repo, [priority, "P2"])
    assert start_fix(git_repo).layers["L2.5"]["source"] == "carried"
    edit(git_repo, change)
    record_fix(git_repo)
    append(git_repo, NO_LONGER)
    assert told in claim_no_proof(git_repo, monkeypatch, capsys)


def test_a_fix_run_takes_no_corrected_verdict_over_its_fix(git_repo):
    """Invariant: a fix run that judged its finding itself records no other verdict while its fix is
    in the tree, whatever the corrected row says.

    Red 2026-12-31 with `run_record._check_order` not looking for early edits at the L2.5 of a fix
    run: DID NOT RAISE RecordRefused.
    """
    owed_verdict(git_repo)
    append_ledger(git_repo, "fix-F-1", 1)
    judge(git_repo)
    edit(git_repo, CODE)
    record_fix(git_repo)
    append(git_repo, row("F-1", "STALE", run_id="fix-F-1", **WHY))
    with pytest.raises(ps.RecordRefused, match="L2.5 cannot be recorded: app.py changed"):
        judge(git_repo, "stale")


def drop_f2(repo):
    """The deferred run `second` corrects F-2 to UNCERTAIN and records L2.5 again."""
    append(repo, row("F-2", "UNCERTAIN", run_id="second", **WHY))
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 1, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=1, uncertain=1), root=repo)


def test_a_deferred_run_makes_no_new_plan_over_a_fix_whose_verdict_changed(git_repo):
    """Invariant: once L4 is recorded, a corrected verdict brings no plan that leaves the fix in the
    tree out.

    Red 2026-12-31 with the refusal of another tree after L4 disabled in
    `pipeline_state._store_prefix_tree`: DID NOT RAISE RecordRefused.
    """
    second(git_repo)
    edit(git_repo, CODE)
    answer(git_repo, "F-1", "F-2")
    drop_f2(git_repo)
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded again after L4"):
        plan(git_repo, to_fix=["F-1"])


def test_l4_lists_no_fix_of_a_finding_a_correction_dropped(git_repo):
    """Invariant: before L4, a corrected verdict makes the fix already made for it one L4 may not
    list.

    Red 2026-12-31 with the refusal under `if wrong:` in `layer_checks._check_l4` disabled: DID NOT
    RAISE RecordRefused.
    """
    second(git_repo)
    edit(git_repo, CODE)
    drop_f2(git_repo)
    with pytest.raises(ps.RecordRefused, match=r"L4 answers F-2 \(UNCERTAIN\)"):
        answer(git_repo, "F-1", "F-2")


# A byte that is not UTF-8


def append_bad_byte(repo, run_id, result):
    """Append an outcome row of `run_id` whose reject_reason holds a byte that is not UTF-8."""
    line = json.dumps({"ts": "2026-12-30T12:00:00+00:00", "run_id": run_id, "fix_id": "FIX-1",
                       "result": result, "reject_reason": "perch\u00e8"}, ensure_ascii=False)
    with ps.ledger_path(repo).open("ab") as fh:
        fh.write(line.encode("latin-1") + b"\n")


def test_a_byte_that_is_not_utf8_holds_no_run_open(repo):
    """Invariant: a row of another run with a byte that is not UTF-8 keeps this one from nothing.

    Red 2026-12-31 with `errors="replace"` taken out of `pipeline_state._ledger`: UnicodeDecodeError
    on byte 0xe8.
    """
    through_l26(repo)
    append_bad_byte(repo, "r2", "fixed")
    state = ps.load(repo)
    assert state is not None
    assert ps.outstanding(state, repo) == []
    assert run_close.close(root=repo) is not None


def test_the_scorecard_reads_past_a_byte_that_is_not_utf8(repo):
    """Invariant: a byte that is not UTF-8 costs the scorecard no row.

    Red 2026-12-31 with `errors="replace"` taken out of `cca_scorecard._parsed`: UnicodeDecodeError
    on byte 0xe8.
    """
    append(repo, row("F-1"))
    append_bad_byte(repo, RUN, "fixed")
    report = cca_scorecard.build(ps.ledger_path(repo), now=datetime(2026, 12, 31,
                                                                    tzinfo=timezone.utc))
    assert (report.rows_scored, report.rows_skipped_malformed) == (1, 0)


def test_a_parked_row_with_a_byte_that_is_not_utf8_is_counted(repo):
    """Invariant: a parked fix is counted whatever bytes its reason holds.

    Red 2026-12-31 with `errors="replace"` taken out of `deferred._parked_rows`: UnicodeDecodeError
    on byte 0xe8.
    """
    append(repo, row("F-1"))
    append_bad_byte(repo, RUN, "parked")
    assert deferred.parked_count(repo, RUN) == 1


# The other readers


def test_a_run_whose_rows_were_all_withdrawn_keeps_its_id(repo):
    """Invariant: a run id the ledger mentions is not given to a new run, even when no verdict row
    of it is left in force.

    Red 2026-12-31 with `disposition_ledger.in_force` also leaving out rows without a verdict: DID
    NOT RAISE.
    """
    append(repo, row("F-1"), withdrawal("F-1"))
    with pytest.raises((ps.RecordRefused, ValueError), match=RUN):
        run_start.start("STANDARD", run_id=RUN, root=repo)


@pytest.mark.parametrize("correction, cells", [
    (row("F-1", **WHY), [(1, 0)]),
    ({"run_id": RUN, "finding_id": "F-1", **WHY}, []),
], ids=["corrected", "withdrawn_without_a_ts"])
def test_the_scorecard_counts_only_the_rows_in_force(tmp_path, correction, cells):
    """Invariant: a corrected finding counts once, by the row in force, and a withdrawn one not at
    all, even when the withdrawal has no `ts` to place it in the window.

    Red 2026-12-31 with `cca_scorecard.load_rows` yielding withdrawn rows: the assertion on `cells`
    failed, [(1, 1)] for [(1, 0)] in the corrected case and [(0, 1)] for [] in the other.
    """
    ledger = write(tmp_path / "ledger.jsonl", [row("F-1", "FALSE_POSITIVE"), correction])
    report = cca_scorecard.build(ledger, now=datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert [(c.confirmed, c.false_positive) for c in report.cells] == cells
    assert report.rows_scored == len(cells) and report.rows_skipped_malformed == 0


def test_the_false_positive_records_read_the_rows_in_force(tmp_path):
    """Invariant: a false positive that was corrected gives its corrected row, or none when the
    corrected verdict is another.

    Red 2026-12-31 with `fp_records.fp_rows` filtering every row: the assertion failed, the list was
    not `[right]`.
    """
    right = row("F-1", "FALSE_POSITIVE", claim="right", **WHY)
    write(ps.ledger_path(tmp_path), [
        row("F-1", "FALSE_POSITIVE", claim="wrong"), row("F-2", "FALSE_POSITIVE"), right,
        row("F-2", **WHY)])
    assert fp_rows(tmp_path, RUN) == [right]


BOGUS = row("F-9", fix_id="FIX-9", finding="SEC-009")
WRONG = row("F-1", "FALSE_POSITIVE", fix_id="FIX-1", finding="SEC-001")
RIGHT = {**WRONG, "verdict": "CONFIRMED", **WHY}


def test_the_backfill_leaves_a_withdrawn_row_out(tmp_path):
    """Invariant: `load_ledger` stores no withdrawn row, and numbers the others by their line.

    Red 2026-12-31 with `load_ledger` storing withdrawn rows: the assertion on `dispositions` failed,
    it held FIX-9.
    """
    [run] = load_ledger(write(tmp_path / "L.jsonl", [BOGUS, WRONG, withdrawal("F-9"), RIGHT]),
                        "acme/widgets", LoadReport())
    assert run.dispositions == {1: {**RIGHT, "_line": 4}}
    assert run.findings == {"SEC-001": {**RIGHT, "_line": 4}}


@pytest.mark.parametrize("older_first", [True, False])
def test_an_older_copy_of_the_ledger_brings_no_withdrawn_row_back(tmp_path, older_first):
    """Invariant: a row one copy withdrew is taken from no copy, whichever is read first.

    Red 2026-12-31 with `merge_runs` leaving out of the `dispositions` of each copy only what that
    copy withdrew: both cases failed at the assertion on `dispositions`. With the same done to
    `findings`: both failed at the assertion on `findings`, which held a FALSE_POSITIVE row when the
    older copy was read first.
    """
    older = write(tmp_path / "a" / "L.jsonl", [BOGUS, WRONG])
    newer = write(tmp_path / "b" / "L.jsonl", [BOGUS, WRONG, withdrawal("F-9"), RIGHT])
    runs = [run for path in ([older, newer] if older_first else [newer, older])
            for run in load_ledger(path, "acme/widgets", LoadReport())]
    [run] = merge_runs(runs)
    assert {n: r["verdict"] for n, r in run.dispositions.items()} == {1: "CONFIRMED"}
    assert {i: r["verdict"] for i, r in run.findings.items()} == {"SEC-001": "CONFIRMED"}


GONE = withdrawal("F-1")
COPIES = [
    pytest.param(copies, kept, id=f"{name}_{n}")
    for name, held, kept in (
        ("alone_and_written_again", ([WRONG, GONE, WRONG],), True),
        ("written_again", ([WRONG, GONE, WRONG], [WRONG, GONE]), True),
        ("withdrawn_again", ([WRONG, GONE, WRONG], [WRONG, GONE, WRONG, GONE]), False),
        ("withdrawn_later", ([WRONG], [WRONG, GONE]), False),
        ("read_twice", ([WRONG, GONE, WRONG], [WRONG, GONE, WRONG], [WRONG, GONE, WRONG, GONE]),
         False),
    )
    for n, copies in enumerate(permutations(held))]


@pytest.mark.parametrize("copies, kept", COPIES)
def test_the_backfill_goes_by_the_latest_state_of_a_row_over_all_copies(tmp_path, copies, kept):
    """Invariant: a row written and withdrawn several times counts by its state in the copy that got
    furthest, in whatever order the copies are read.

    Red 2026-12-31 with `gone_from` adding the copies up in place of taking the most: every case of
    withdrawn_again, withdrawn_later and read_twice failed, `dispositions` held FIX-1.

    Red 2026-12-31 with `gone_from` naming every row withdrawn once: every case of
    alone_and_written_again and written_again failed, `dispositions` was empty.

    Red 2026-12-31 with `merge_runs` leaving out of the `dispositions` of each copy only what that
    copy withdrew: every case of withdrawn_again, withdrawn_later and read_twice failed,
    `dispositions` held FIX-1. With the same done to `findings`: the same cases failed, `findings`
    held SEC-001.
    """
    runs = [run for n, rows in enumerate(copies)
            for run in load_ledger(write(tmp_path / str(n) / "L.jsonl", rows), "acme/widgets",
                                   LoadReport())]
    [run] = merge_runs(runs)
    assert {n: r["verdict"] for n, r in run.dispositions.items()} == (
        {1: "FALSE_POSITIVE"} if kept else {})
    assert list(run.findings) == (["SEC-001"] if kept else [])


@pytest.mark.parametrize("older, newer", [("a", "b"), ("b", "a")])
def test_the_precision_harness_reads_the_rows_in_force_of_every_copy(tmp_path, monkeypatch, older,
                                                                    newer):
    """Invariant: a row one copy of the ledger withdrew is counted from no copy, whichever copy is
    read first.

    Red 2026-12-31 with `_all_rows` leaving out nothing that another copy withdrew: both cases
    failed at the assertion, the list was not `[RIGHT]`.
    """
    write(tmp_path / older / "AUDITOR_SCORECARD.jsonl", [BOGUS, WRONG])
    write(tmp_path / newer / "AUDITOR_SCORECARD.jsonl", [BOGUS, WRONG, withdrawal("F-9"), RIGHT])
    found = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pattern: iter(sorted(found(self, pattern))))
    assert l1._all_rows(tmp_path) == [RIGHT]


@pytest.mark.parametrize("copies, kept", COPIES)
def test_the_precision_harness_goes_by_the_latest_state_of_a_row_over_all_copies(
        tmp_path, monkeypatch, copies, kept):
    """Invariant: a row written and withdrawn several times counts by its state in the copy that got
    furthest, in whatever order the copies are read.

    Red 2026-12-31 with `gone_from` adding the copies up in place of taking the most: every case of
    withdrawn_again, withdrawn_later and read_twice failed, the list held a row.

    Red 2026-12-31 with `gone_from` naming every row withdrawn once: every case of
    alone_and_written_again and written_again failed, the list was empty.

    Red 2026-12-31 with `_all_rows` leaving out nothing that another copy withdrew: every case of
    withdrawn_again, withdrawn_later and read_twice failed, the list held a row.
    """
    for n, rows in enumerate(copies):
        write(tmp_path / str(n) / "AUDITOR_SCORECARD.jsonl", rows)
    found = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pattern: iter(sorted(found(self, pattern))))
    assert l1._all_rows(tmp_path) == ([WRONG] if kept else [])


ONE = row("F-1")
FIXED = row("F-1", **WHY)

RULE = {
    "a_correction_withdraws_the_earlier_row": ([ONE, FIXED], {0}),
    "it_withdraws_every_earlier_row": ([ONE, ONE, FIXED], {0, 1}),
    "it_withdraws_no_later_row": ([ONE, FIXED, ONE], {0}),
    "a_later_correction_withdraws_it_too": ([ONE, FIXED, FIXED], {0, 1}),
    "without_a_verdict_it_only_withdraws": ([ONE, withdrawal("F-1"), withdrawal("F-1")], {0}),
    "a_blank_corrects": ([ONE, row("F-1", corrects=" ")], set()),
    "a_corrects_that_is_no_string": ([ONE, row("F-1", corrects=True)], set()),
    "a_result": ([ONE, row("F-1", result=None, **WHY)], {0}),
    "an_outcome": ([ONE, row("F-1", outcome="x", **WHY)], {0}),
    "an_architect_verdict": ([ONE, row("F-1", architect_verdict="x", **WHY)], {0}),
    "a_result_without_a_verdict": ([ONE, {**withdrawal("F-1"), "result": None}], set()),
    "an_outcome_without_a_verdict": ([ONE, {**withdrawal("F-1"), "outcome": "x"}], set()),
    "an_architect_verdict_without_a_verdict": (
        [ONE, {**withdrawal("F-1"), "architect_verdict": "x"}], set()),
    "a_verdict_row_with_a_result_can_be_withdrawn": (
        [ONE, row("F-1", result="x", **WHY), FIXED], {0, 1}),
    "a_row_without_a_verdict_stays": (
        [{"run_id": RUN, "finding_id": "F-1", "result": "fixed"}, FIXED], set()),
    "another_run": ([ONE, row("F-1", run_id="r2", **WHY)], set()),
    "a_run_id_is_compared_as_text": ([row("F-1", run_id=7), row("F-1", run_id="7", **WHY)], {0}),
    "an_empty_run_id": ([row("F-1", run_id=""), row("F-1", run_id="", **WHY)], set()),
    "a_null_run_id": ([row("F-1", run_id=None), row("F-1", run_id=None, **WHY)], set()),
    "no_run_id": ([{"finding_id": "F-1", "verdict": "CONFIRMED"},
                   {"finding_id": "F-1", "verdict": "CONFIRMED", **WHY}], set()),
    "another_finding": ([ONE, row("F-2", **WHY)], set()),
    "every_row_that_names_no_finding_is_one_group": (
        [UNNAMED, row(None), row(""), row(5), row(["F-1"]), ONE, withdrawal(None)],
        {0, 1, 2, 3, 4}),
    "a_correction_without_a_finding_id_is_of_that_group": ([row(None), {**UNNAMED, **WHY}], {0}),
}


@pytest.mark.parametrize("rows, gone", RULE.values(), ids=RULE.keys())
def test_the_scorecards_copy_of_the_rule_is_the_packages(rows, gone):
    """Invariant: the scorecard, installed alone, withdraws the rows the package withdraws.

    Red 2026-12-31 with the scorecard's copy never taking a row that holds an outcome key as a
    correction: the cases a_result, an_outcome and an_architect_verdict failed, an empty set for
    {0}.

    Red 2026-12-31 with `disposition_ledger._corrects` not looking at the outcome keys: the cases
    a_result_without_a_verdict, an_outcome_without_a_verdict and
    an_architect_verdict_without_a_verdict failed, {0} for an empty set.
    """
    assert disposition_ledger.withdrawn(rows) == gone
    assert cca_scorecard.withdrawn(rows) == gone
