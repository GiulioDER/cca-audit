"""An L4 entry may name its finding `finding_id`; every reader still finds it under `finding`."""

from __future__ import annotations

import json

import pytest
from conftest import write_output
from test_fix_runs import closed_audit, edit, start_fix
from test_pipeline_state import _closed_before_0182

from cca_checks import deferred_offer, layer_outputs, run_record
from cca_checks import pipeline_state as ps


def test_a_fix_run_records_an_entry_spelt_finding_id(git_repo):
    """Invariant: a fix run reads the finding of an entry spelt `finding_id`: it refuses another
    run's finding and records its own.

    Red 2026-12-30 with layer_outputs.py of commit 63d3c7a: KeyError 'finding' in place of the
    refusal."""
    closed_audit(git_repo, ["P2", "P2"])
    start_fix(git_repo)
    edit(git_repo)

    def record(finding):
        entry = {"fix_id": "FIX-1", "finding_id": finding, "files": ["app.py"]}
        return run_record.record("L4", fixes=1, output=write_output(git_repo, [entry]),
                                 root=git_repo)

    with pytest.raises(ps.RecordRefused, match="this run fixes F-1 only"):
        record("F-2")
    assert "L4" in record("F-1").layers


@pytest.mark.parametrize("entry", [
    {"fix_id": "FIX-1", "finding_id": "F-1", "files": ["a.py"]},
    {"finding_id": "F-1", "files": ["a.py"]},
    {"fix_id": "FIX-1", "finding": None, "finding_id": "F-1"},
    {"fix_id": "FIX-1", "finding": "", "finding_id": "F-1"},
], ids=["finding_id", "no-fix-id", "null-finding", "blank-finding"])
def test_the_resolved_id_is_the_finding(entry):
    """Invariant: the id read from `finding_id` is returned as `finding`, over a null or blank one,
    and the rest of the entry is unchanged.

    Red 2026-12-30 with layer_outputs.py of commit 63d3c7a: all four cases came back without F-1
    under `finding`."""
    assert layer_outputs.l4_fixes([entry]) == [{**entry, "finding": "F-1"}]


def test_an_old_run_with_that_spelling_still_offers_its_parked_finding(git_repo):
    """Invariant: a run closed before 0.18.2 whose stored L4 spells the finding `finding_id` still
    offers the finding its parked fix left unfixed.

    Red 2026-12-30 with layer_outputs.py of commit 63d3c7a: KeyError 'finding' in place of the
    pool."""
    _closed_before_0182(git_repo)
    path = git_repo / ".claude/audits/runs/parent/L4.json"
    [entry] = json.loads(path.read_text(encoding="utf-8"))
    entry["finding_id"] = entry.pop("finding")
    path.write_text(json.dumps([entry]), encoding="utf-8")
    offer = deferred_offer.deferred_report(root=git_repo)
    assert [f["id"] for f in offer.pool] == ["F-3", "F-4", "F-5", "F-1"]
