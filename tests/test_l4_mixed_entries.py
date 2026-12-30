"""An L4 entry that names its findings in more than one spelling answers all of them."""

from __future__ import annotations

import json

import pytest
from conftest import write_output
from test_bugs_forward import MERGE, make_record
from test_fix_runs import closed_audit, edit, start_fix

from cca_checks import layer_outputs, run_record
from cca_checks import pipeline_state as ps
from cca_checks.bugs.forward import rows_for
from cca_checks.fixaudit import SIZE_THRESHOLD, Hunk, auditors_for, size_report


def answered(**spelt) -> list[str | None]:
    fixes = layer_outputs.l4_fixes([{"fix_id": "FIX-1", "files": ["a.py"], **spelt}])
    assert all((f["fix_id"], f["files"]) == ("FIX-1", ["a.py"]) for f in fixes)
    return [f.get("finding") for f in fixes]


def test_a_fix_run_refuses_another_finding_beside_its_own(git_repo):
    """Invariant: a fix run refuses an entry whose list names another finding, also when its
    `finding` is the one the run fixes; a list that names only that one is accepted.

    Red 2026-12-30 with layer_outputs.py of commit f4976e2: DID NOT RAISE RecordRefused."""
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    edit(git_repo)

    def record(listed):
        entry = {"fix_id": "FIX-1", "finding": "F-1", "findings": listed, "files": ["app.py"]}
        return run_record.record("L4", fixes=1, output=write_output(git_repo, [entry]),
                                 root=git_repo)

    with pytest.raises(ps.RecordRefused, match="this run fixes F-1 only"):
        record(["F-1", "F-2"])
    assert "L4" in record(["F-1"]).layers


@pytest.mark.parametrize("spelt, ids", [
    ({"finding": "F-1", "finding_id": "F-2"}, ["F-1", "F-2"]),
    ({"finding": "F-1", "findings": ["F-1", "F-2"]}, ["F-1", "F-2"]),
    ({"finding": "F-1", "finding_ids": ["F-2"]}, ["F-1", "F-2"]),
    ({"finding_id": "F-1", "findings": ["F-2"]}, ["F-1", "F-2"]),
    ({"finding_id": "F-1", "finding_ids": ["F-2", "F-1"]}, ["F-1", "F-2"]),
    ({"findings": ["F-1", "F-2"], "finding_ids": ["F-2", "F-3"]}, ["F-1", "F-2", "F-3"]),
    ({"findings": None, "finding_ids": ["F-1"]}, ["F-1"]),
], ids=["finding+finding_id", "finding+findings", "finding+finding_ids", "finding_id+findings",
        "finding_id+finding_ids", "findings+finding_ids", "null+finding_ids"])
def test_two_spellings_answer_every_finding_once(spelt, ids):
    """Invariant: the findings of every spelling are answered, each once, in the order `finding`,
    `finding_id`, `findings`, `finding_ids`; a null spelling counts as absent.

    Red 2026-12-30 with layer_outputs.py of commit f4976e2: six cases lost a finding, and the null
    one was refused as naming none."""
    assert answered(**spelt) == ids


@pytest.mark.parametrize("spelt", [
    {"finding": "F-1", "findings": "F-2"},
    {"finding": "F-1", "finding_ids": {"F-2": True}},
    {"finding": "F-1", "findings": ["F-1", 2]},
    {"finding": "F-1", "findings": ["F-1", ""]},
    {"finding": "F-1", "finding_id": 2},
], ids=["string", "object", "number-in-list", "empty-in-list", "number"])
def test_a_spelling_that_cannot_be_read_is_refused(spelt):
    """Invariant: a readable `finding` does not excuse another spelling that is malformed.

    Red 2026-12-30 with layer_outputs.py of commit f4976e2: DID NOT RAISE ShapeError in all five
    cases."""
    with pytest.raises(layer_outputs.ShapeError, match=(
            'L4 entry 0 needs "findings" and "finding_ids" to be lists, and each finding id a '
            "non-empty string")):
        layer_outputs.l4_fixes([{"fix_id": "FIX-1", **spelt}])


def test_a_mixed_entry_builds_a_ledger_row_for_each_finding(tmp_path):
    """Invariant: the ledger gets a row for every finding a mixed entry names.

    Red 2026-12-30 with layer_outputs.py of commit f4976e2: the row of DOC-001 was missing."""
    rec = make_record(tmp_path)
    (rec / "L4.json").write_text(json.dumps([
        {"fix_id": "FIX-001", "finding": "BUG-001", "findings": ["BUG-001", "DOC-001"],
         "files": ["a.py"]}]))
    assert [r.finding_id for r in rows_for(rec, MERGE)] == ["BUG-001", "DOC-001"]


def sizes(*others) -> list[dict]:
    """The size report of a fix of two findings, and of `others`, over one large hunk of a.py."""
    big = ("x",) * (SIZE_THRESHOLD + 2)
    mixed = {"fix_id": "FIX-1", "finding": "F-1", "findings": ["F-1", "F-2"], "files": ["a.py"]}
    return size_report([Hunk("a.py", 1, 0, 1, len(big), (), big)],
                       layer_outputs.l4_fixes([mixed, *others]))


def test_a_fix_of_two_findings_is_sized_once():
    """Invariant: a fix is measured by all of its lines, however many findings it names.

    Red 2026-12-30 with fixaudit.py of commit f4976e2: two rows, each with half the lines and
    `over` False."""
    assert sizes() == [{"fix_id": "FIX-1", "lines": SIZE_THRESHOLD + 2, "over": True,
                        "has_reason": False}]


def test_a_file_shared_by_two_fixes_counts_half_to_each():
    """Invariant: a shared file is split between the fixes that list it, not between their
    findings.

    Red 2026-12-30 with fixaudit.py of commit f4976e2: three rows, each with a third of the
    lines."""
    report = sizes({"fix_id": "FIX-2", "finding": "F-3", "files": ["a.py"]})
    half = (SIZE_THRESHOLD + 2) / 2
    assert [(r["fix_id"], r["lines"]) for r in report] == [("FIX-1", half), ("FIX-2", half)]


def test_an_auditor_is_ranked_by_fixes_not_by_findings():
    """Invariant: the auditor that two fixes need comes before the one that a single fix of three
    findings needs.

    Red 2026-12-30 with fixaudit.py of commit f4976e2: bug-auditor came first."""
    fixes = layer_outputs.l4_fixes([
        {"fix_id": "FIX-1", "finding": "F-1", "findings": ["F-1", "F-2", "F-3"]},
        {"fix_id": "FIX-2", "finding": "F-4"},
        {"fix_id": "FIX-3", "finding": "F-5"}])
    categories = {**dict.fromkeys(("F-1", "F-2", "F-3"), "bug-auditor"),
                  **dict.fromkeys(("F-4", "F-5"), "numeric-auditor")}
    assert auditors_for(fixes, [], categories) == ["numeric-auditor", "bug-auditor"]


@pytest.mark.parametrize("entry", [
    {"fix_id": "FIX-1", "finding": "F-1", "files": ["a.py"]},
    {"fix_id": "FIX-1", "finding_id": "F-1", "files": ["a.py"]},
    {"finding": "F-1"},
    {"fix_id": "FIX-1", "finding": "", "finding_id": "F-1"},
], ids=["finding", "finding_id", "no-fix-id", "blank-finding"])
def test_one_singular_spelling_is_returned_as_it_is(entry):
    """Control, green before and after. The blank case was red 2026-12-30 with a blank id read as
    present."""
    assert layer_outputs.l4_fixes([entry]) == [entry]


@pytest.mark.parametrize("spelt, ids", [
    ({"findings": ["F-1", "F-2"]}, ["F-1", "F-2"]),
    ({"finding_ids": ["F-1", "F-2"]}, ["F-1", "F-2"]),
    ({"finding": "F-1", "findings": []}, ["F-1"]),
], ids=["findings", "finding_ids", "finding+empty"])
def test_one_list_is_expanded(spelt, ids):
    """Control, green before and after."""
    assert answered(**spelt) == ids


@pytest.mark.parametrize("spelt", [{}, {"finding": None, "findings": None}, {"finding": ""}],
                         ids=["absent", "null", "blank"])
def test_an_entry_without_any_id_names_no_finding(spelt):
    """Control, green before and after. The blank case was red 2026-12-30 with a blank id read as
    present."""
    with pytest.raises(layer_outputs.ShapeError, match="L4 entry 0 names no finding"):
        layer_outputs.l4_fixes([{"fix_id": "FIX-1", **spelt}])
