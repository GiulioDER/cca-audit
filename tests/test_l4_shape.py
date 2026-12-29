"""L4 files in either stored shape reach the ledger, and a shape nothing can read is refused.

Measured 2026-10-28: 12 runs captured from 2026-10-21 to 2026-10-27, by both clients, stored L4
as an object, `{"fixes": [...]}`, whose entries were canonical or `{"id": "FIX-1", "findings":
[...]}`. `forward.rows_and_skips` iterated the object as a list, found nothing, and resolve
reported every one as "no ledger rows could be built", so their fixes never reached the ledger.
"""
from __future__ import annotations

import json

import pytest
from conftest import findings_output, plan_output, verdicts_output, write_output
from test_bugs_forward import MERGE, make_record

from cca_checks import layer_outputs, run_record, run_start
from cca_checks import pipeline_state as ps
from cca_checks.bugs.forward import rows_for


@pytest.mark.parametrize("entries", [
    [{"id": "FIX-001", "findings": ["BUG-001", "DOC-001"], "files": ["a.py"]}],
    [{"fix_id": "FIX-001", "finding_id": "BUG-001", "files": ["a.py"]},
     {"fix_id": "FIX-002", "finding_id": "DOC-001", "files": ["b.py"]}],
])
def test_an_object_shaped_l4_still_builds_ledger_rows(tmp_path, entries):
    """Invariant: `{"fixes": [...]}` builds one row per finding, whether its entries list
    `findings` under a fix `id` or are canonical; keys beside `fixes` hold no applied fix.

    Red 2026-10-28: mutation in `forward.rows_and_skips`, `entries = l4_fixes(...)` back to
    `entries = [e for e in _load(record, "L4.json", []) if isinstance(e, dict)]`; failed at
    `assert ids == ["BUG-001", "DOC-001"]` ([] for both cases).
    """
    rec = make_record(tmp_path)
    (rec / "L4.json").write_text(json.dumps({"fixes": entries, "parked": ["SEC-009"]}))
    ids = [r.finding_id for r in rows_for(rec, MERGE)]
    assert ids == ["BUG-001", "DOC-001"]


def test_an_l4_entry_naming_no_finding_is_a_shape_error():
    """Invariant: an entry with no finding id in any of its spellings is refused, not dropped
    (a control on the normaliser's refusal; the record-time test below proves it is used)."""
    with pytest.raises(layer_outputs.ShapeError):
        layer_outputs.l4_fixes({"fixes": [{"files": ["a.py"]}]})
    with pytest.raises(layer_outputs.ShapeError):
        layer_outputs.l4_fixes({"applied": []})


def test_record_l4_refuses_a_file_the_ledger_cannot_read(git_repo):
    """Invariant: `pipeline record L4` refuses an L4 file in neither readable shape, so the run
    is corrected while it is open instead of losing its fixes at resolve.

    Red 2026-10-28: mutation deleting the `elif layer == "L4":` branch of
    `pipeline_state._check_shape`; failed at `pytest.raises(ps.RecordRefused)` (DID NOT RAISE).
    """
    run_start.start("FAST", root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    run_record.record("L2", counts={"unique": 1}, output=findings_output(git_repo, 1), root=git_repo)
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(git_repo, confirmed=1), root=git_repo)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(git_repo, to_fix=1), root=git_repo)
    (git_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(ps.RecordRefused) as refused:
        run_record.record("L4", fixes=1, output=write_output(git_repo, {"applied": [{"id": "FIX-1"}]}),
                          root=git_repo)
    assert "L4" in str(refused.value)
    assert "L4" not in ps.load(git_repo).layers


def test_finding_ids_build_one_ledger_row_per_finding(tmp_path):
    """Invariant: an L4 entry listing its findings under `finding_ids` builds one ledger row per
    finding, each with the finding's own claim, not one row keyed by the fix id.

    Seen 2026-12-05: runs from 2026-10-28 to 2026-11-18 wrote `{"fix_id": "FIX-005",
    "finding_ids": [...]}`; the ledger held one bug `FIX-005` with no description and no row for
    the findings it fixed.

    Red 2026-12-05: baseline origin/master 4069afb (`l4_fixes` before this change); failed at
    `assert [r.finding_id for r in rows] == ["BUG-001", "DOC-001"]` (['FIX-001']).
    """
    rec = make_record(tmp_path)
    (rec / "L4.json").write_text(json.dumps([
        {"fix_id": "FIX-001", "finding_ids": ["BUG-001", "DOC-001"], "files": ["a.py"]}]))
    rows = rows_for(rec, MERGE)
    assert [r.finding_id for r in rows] == ["BUG-001", "DOC-001"]
    assert rows[0].summary == "dry run creates the file"


@pytest.mark.parametrize("entry", [
    {"fix_id": "TESTS", "finding_id": None, "files": ["tests/test_a.py"]},
    {"fix_id": "SUPPORT", "files": ["a.py"]},
])
def test_an_entry_naming_only_its_fix_id_is_a_shape_error(entry):
    """Invariant: the fix id is never read as the finding; an entry that names a fix but no
    finding is refused, so `pipeline record L4` refuses it while the run is open.

    Red 2026-12-05: baseline origin/master 4069afb, where the fix id stood in for a missing
    finding; both cases failed at `pytest.raises(layer_outputs.ShapeError)` (DID NOT RAISE).
    """
    with pytest.raises(layer_outputs.ShapeError):
        layer_outputs.l4_fixes([entry])
