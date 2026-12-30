"""What the refusal of a deferral at L2.5 says on each tier (DOC-004)."""

from __future__ import annotations

import pytest
from conftest import append_ledger, findings_output, write_output

from cca_checks import pipeline_state as ps
from cca_checks import run_record, run_start

_FP_CHECK = ("Have fp-check verify each finding named and record its verdict, UNCERTAIN when it "
             "cannot settle it")
_LIGHT = {
    "FAST": ("L2.5 defers F-1 (P1), but on FAST it may pass on unverified only P2 and P3 findings. "
             + _FP_CHECK),
    "LITE": ("L2.5 defers F-1 (P1), but on LITE it may pass on unverified only P2 and P3 findings. "
             'Give each finding named CONFIRMED, with "settled_by", when a tool confirms it, and '
             "UNCERTAIN when none does"),
}


def _to_l2(repo, tier, priorities, classes=None) -> None:
    run_start.start(tier, run_id="r1", root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": len(priorities)},
                      output=findings_output(repo, len(priorities), priorities=priorities,
                                             classes=classes), root=repo)


def _record_l25(repo, verdicts: dict[str, str]) -> None:
    given = list(verdicts.values())
    counts = {"confirmed": 0, "fp": 0, "uncertain": given.count("UNCERTAIN"), "duplicate": 0,
              "unverified": given.count("DEFERRED")}
    rows = [{"id": i, "verdict": verdict} for i, verdict in verdicts.items()]
    run_record.record("L2.5", counts=counts, output=write_output(repo, rows), root=repo)


@pytest.mark.parametrize("tier", ["FAST", "LITE"])
def test_a_light_run_is_told_only_its_p1_is_barred(git_repo, tier):
    """Invariant: on FAST and LITE, which may pass any P2 or P3 on unverified, the refusal of a
    deferred P1 says so for the run's own tier and says how to give the P1 a verdict there.

    Red 2026-12-30 with layer_checks.py of commit 0fa1a09: on both tiers the reason ended in
    "and on FAST any P2 or P3"."""
    _to_l2(git_repo, tier, {"F-1": "P1", "F-2": "P2"})
    with pytest.raises(ps.RecordRefused) as exc:
        _record_l25(git_repo, {"F-1": "DEFERRED", "F-2": "DEFERRED"})
    assert str(exc.value) == _LIGHT[tier]


@pytest.mark.parametrize("tier", ["STANDARD", "DEEP"])
def test_a_full_run_is_told_which_p3_it_may_defer(git_repo, tier):
    """Invariant: on STANDARD and DEEP the refusal names every barred finding, not the P3 that may
    be deferred, and lists the P3 classes that may.

    Red 2026-12-30 with layer_checks.py of commit 0fa1a09: on both tiers the reason ended in
    "and on FAST any P2 or P3"."""
    _to_l2(git_repo, tier, {"F-1": "P1", "F-2": "P2", "F-3": "P3", "F-4": "P3"},
           {"F-3": "logic-error", "F-4": "doc-drift"})
    with pytest.raises(ps.RecordRefused) as exc:
        _record_l25(git_repo, dict.fromkeys(("F-1", "F-2", "F-3", "F-4"), "DEFERRED"))
    assert str(exc.value) == (
        f"L2.5 defers F-1 (P1), F-2 (P2), F-3 (P3 logic-error), but on {tier} it may pass on "
        "unverified only a P3 of class performance, test-weakness, doc-drift, duplication or "
        f"maintainability. {_FP_CHECK}")


def test_lite_accepts_the_p1_uncertain_and_the_p2_deferred(git_repo, monkeypatch):
    """Control, green before and after."""
    monkeypatch.chdir(git_repo)
    _to_l2(git_repo, "LITE", {"F-1": "P1", "F-2": "P2"})
    _record_l25(git_repo, {"F-1": "UNCERTAIN", "F-2": "DEFERRED"})
    state = ps.load(git_repo)
    assert state is not None and state.layers["L2.5"]["counts"]["unverified"] == 1


def test_standard_accepts_the_p2_uncertain_with_its_ledger_row(git_repo):
    """Control, green before and after."""
    _to_l2(git_repo, "STANDARD", {"F-1": "P2"})
    append_ledger(git_repo, "r1", 1, verdict="UNCERTAIN")
    _record_l25(git_repo, {"F-1": "UNCERTAIN"})
    state = ps.load(git_repo)
    assert state is not None and state.layers["L2.5"]["counts"]["uncertain"] == 1
