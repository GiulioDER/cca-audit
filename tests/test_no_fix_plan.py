"""`record L3` is refused in a run opened with `--no-fix` (STAKES-005)."""

from __future__ import annotations

import json
import re

import pytest
from conftest import finding_id
from test_fix_runs import edit, plan, through_l26

from cca_checks import fix_queue, layer_checks, run_close
from cca_checks import pipeline_state as ps

PLANS = pytest.mark.parametrize(("tier", "priorities", "lists"), [
    ("STANDARD", ["P2"], {"queue": ["F-1"]}),
    ("STANDARD", ["P3"], {"deferred": ["F-1"]}),
    ("STANDARD", [], {}),
    ("LITE", ["P1"], {"to_fix": ["F-1"]}),
], ids=["queue", "deferred", "empty", "lite"])


@PLANS
def test_a_no_fix_run_records_no_plan_and_closes(git_repo, monkeypatch, tier, priorities, lists):
    """Invariant: a no-fix run takes no plan, and closes with no queue and with every confirmed
    finding in its pool.

    Red 2026-12-30 with layer_checks.py of commit 7a4bf0b: all four cases ended in DID NOT RAISE.
    With `pipeline close` taken out of the refusal, all four failed at the assertion on it."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    through_l26(git_repo, priorities, tier=tier, no_fix=True)
    with pytest.raises(ps.RecordRefused, match=re.escape("--no-fix")) as refused:
        plan(git_repo, **lists)
    assert "pipeline close" in str(refused.value)
    state = ps.load(git_repo)
    assert state is not None and "L3" not in state.layers
    run_close.close(root=git_repo)
    assert not fix_queue.path(git_repo, "audit").exists()
    summary = git_repo / ".claude" / "audits" / "runs" / "audit" / "summary.json"
    assert json.loads(summary.read_text(encoding="utf-8"))["pool"] == [
        finding_id(i) for i in range(1, len(priorities) + 1)]


@PLANS
def test_a_run_that_fixes_records_the_same_plan(git_repo, monkeypatch, tier, priorities, lists):
    """Control, green before and after: without `--no-fix` each of these plans is recorded."""
    monkeypatch.setattr(layer_checks, "_settle_again", lambda *_: None)
    through_l26(git_repo, priorities, tier=tier)
    assert "L3" in plan(git_repo, **lists).layers


def test_the_next_step_names_what_keeps_a_no_fix_run_open(git_repo):
    """Invariant: in a no-fix run whose tree changed, the refused plan names `pipeline close` as the
    next step, and that step names what keeps the run open: the changed working tree.

    Red 2026-12-30 in the same two ways: DID NOT RAISE, and the assertion on `pipeline close`."""
    through_l26(git_repo, ["P2"], no_fix=True)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match=re.escape("--no-fix")) as refused:
        plan(git_repo, queue=["F-1"])
    assert "pipeline close" in str(refused.value)
    with pytest.raises(ps.RecordRefused, match="working tree changed"):
        run_close.close(root=git_repo)
