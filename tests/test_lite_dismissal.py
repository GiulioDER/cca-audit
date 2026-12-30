"""On LITE no tool dismisses a finding.

A checker answers FALSE_POSITIVE when it found nothing of the kind it checks for, whatever the
finding says. Nothing later in a LITE run looks at a dismissed finding, so L2.5 takes no
FALSE_POSITIVE there: the finding stays unverified, with what the tool said beside it.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import write_output
from test_lite_tier import _commit

from cca_checks import pipeline_state as ps
from cca_checks import run_record, run_start, settle

_SOURCE = "def value(n):\n    return 1 / n\n"
_UNRELATED = {"claim_type": "clock_leak", "file": "lite.py", "line": 2}


def _through_l2(repo, monkeypatch, *priorities, tier="LITE"):
    """A run over lite.py through L2, with one division by zero finding per priority."""
    _commit(repo, "lite.py", _SOURCE)
    monkeypatch.chdir(repo)
    run_start.start(tier, root=repo)
    findings = [{"id": f"F-{n}", "auditor": "cca-lite", "category": "division-by-zero",
                 "defect_class": "numeric", "priority": priority, "file": "lite.py", "line": 2,
                 "claim": "value(0) divides by zero", "high_stakes": False}
                for n, priority in enumerate(priorities, 1)]
    run_record.record("L1", detail="cca-lite", output=write_output(repo, findings), root=repo)
    run_record.record("L2", counts={"unique": len(findings)}, output=write_output(repo, findings),
                      root=repo)


def _l25(repo, *rows, **counts):
    full = {"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0, **counts}
    return run_record.record("L2.5", counts=full, output=write_output(repo, list(rows)), root=repo)


@pytest.mark.parametrize("priority", ["P1", "P2"])
def test_a_lite_false_positive_is_refused_though_the_named_tool_gives_it(git_repo, monkeypatch,
                                                                         priority):
    """Invariant: a LITE L2.5 takes no FALSE_POSITIVE, even one the named checker does give. The
    finding is a division by zero and the claim is `clock_leak`, whose checker finds no clock.
    Red 2026-12-30, tests/test_lite_dismissal.py::test_a_lite_false_positive_is_refused_though_the_named_tool_gives_it:
    with `layer_checks.py` of cf63c76 both cases failed at `pytest.raises`, DID NOT RAISE
    RecordRefused."""
    _through_l2(git_repo, monkeypatch, priority)
    row = {"id": "F-1", "verdict": "FALSE_POSITIVE", "settled_by": _UNRELATED}
    with pytest.raises(ps.RecordRefused, match="no tool dismisses a finding") as refused:
        _l25(git_repo, row, fp=1)
    assert "P1 UNCERTAIN and a P2 or P3 DEFERRED" in str(refused.value)


@pytest.mark.parametrize("how", [{"settled_by": _UNRELATED},
                                 {"settled_by": {"repro": "test_f.py"}}, {}],
                         ids=["check", "repro", "nothing-named"])
def test_a_lite_false_positive_is_refused_before_any_tool_runs(git_repo, monkeypatch, how):
    """Invariant: the refusal needs no tool, so none runs, not even for a CONFIRMED listed
    before the FALSE_POSITIVE.
    Red 2026-12-30, tests/test_lite_dismissal.py::test_a_lite_false_positive_is_refused_before_any_tool_runs:
    with `layer_checks.py` of cf63c76 all three cases failed with AssertionError, "a tool ran"."""
    def ran(*_):
        raise AssertionError("a tool ran")

    monkeypatch.setattr(settle, "_check", ran)
    monkeypatch.setattr(settle, "_repro", ran)
    _through_l2(git_repo, monkeypatch, "P1", "P1")
    with pytest.raises(ps.RecordRefused, match="F-2 FALSE_POSITIVE.*no tool dismisses a finding"):
        _l25(git_repo, {"id": "F-1", "verdict": "CONFIRMED", "settled_by": _UNRELATED},
             {"id": "F-2", "verdict": "FALSE_POSITIVE", **how}, confirmed=1, fp=1)


def test_an_unconfirmed_lite_finding_keeps_what_the_tool_said(git_repo, monkeypatch):
    """Control: a P1 UNCERTAIN and a P2 DEFERRED are taken with the tool's words beside them, and
    the stored L2.5 file still holds those words. The refusal tells the agent to write these rows.
    They were taken before LITE refused FALSE_POSITIVE too, so no red proof applies to it."""
    _through_l2(git_repo, monkeypatch, "P1", "P2")
    said = {"source": "ast", "evidence": "ast: no wall-clock read @ lite.py:2"}
    rows = [{"id": "F-1", "verdict": "UNCERTAIN", "tool_said": said},
            {"id": "F-2", "verdict": "DEFERRED", "tool_said": said}]
    state = _l25(git_repo, *rows, uncertain=1, unverified=1)
    stored = git_repo / ".claude" / "audits" / "runs" / state.run_id / "L2.5.json"
    assert json.loads(stored.read_text(encoding="utf-8")) == rows


def test_fast_still_takes_a_false_positive(git_repo, monkeypatch):
    """Control: only LITE refuses the verdict; on FAST it is fp-check's and is recorded as
    before. It passes with and without the LITE rule, so no red proof applies to it."""
    _through_l2(git_repo, monkeypatch, "P1", tier="FAST")
    assert "L2.5" in _l25(git_repo, {"id": "F-1", "verdict": "FALSE_POSITIVE"}, fp=1).layers


def test_the_lite_command_dismisses_nothing():
    """Invariant: `/cca-lite` tells the agent to count no false positive, to keep what the tool
    said, and to report no finding as dropped.
    Red 2026-12-30, tests/test_lite_dismissal.py::test_the_lite_command_dismisses_nothing:
    with `cca-lite.md` of cf63c76 it failed at the first assertion, `assert "--fp 0 " in text`."""
    text = (pathlib.Path(ps.__file__).parent / "plugin" / "opencode" / "commands"
            / "cca-lite.md").read_text(encoding="utf-8")
    assert "--fp 0 " in text
    assert '"tool_said"' in text
    assert "CONFIRMED or FALSE_POSITIVE" not in text
    assert "dropped" not in text
