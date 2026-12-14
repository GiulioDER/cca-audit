"""Every fix that changes code owes a RED proof at L5.6, whatever its finding's priority."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import append_ledger, findings_output, plan_output, verdicts_output, write_output

from cca_checks import pipeline_state as ps
from cca_checks.plugin.tools import cca_tautology_check as tc

BEFORE = 'def clip(s):\n    """Clip to 63."""\n    return s[:63]\n'
CODE = 'def clip(s):\n    """Clip to 63."""\n    return s.encode()[:63].decode("utf-8", "ignore")\n'
DOCS = 'def clip(s):\n    """Clip to 63 characters."""\n    # one comment more\n    return s[:63]\n'


def _through_l5(repo: Path, after: str, tier: str = "DEEP") -> None:
    """A run whose only finding is P3, fixed by FIX-001 in clip.py, recorded through L5."""
    (repo / "clip.py").write_text(BEFORE, encoding="utf-8")
    state = ps.start(tier, root=repo)
    ps.record("L1", detail="6 auditors", output=write_output(repo), root=repo)
    ps.record("L2", counts={"unique": 1},
              output=findings_output(repo, 1, priorities={"F-1": "P3"}), root=repo)
    append_ledger(repo, state.run_id, 1)
    ps.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
              output=verdicts_output(repo, confirmed=1), root=repo)
    ps.record("L2.6", detail="0 cells", source="tool", root=repo)
    ps.record("L3", counts={"to_fix": 1}, output=plan_output(repo, to_fix=1), root=repo)
    tc.cmd_snapshot([Path("clip.py")], tc.DEFAULT_SNAPDIR)
    (repo / "clip.py").write_text(after, encoding="utf-8")
    l4 = repo / ".claude" / "audits" / "out" / "L4.json"
    l4.parent.mkdir(parents=True, exist_ok=True)
    l4.write_text(json.dumps([{"fix_id": "FIX-001", "finding": "F-1", "files": ["clip.py"],
                               "sibling_patterns": [], "sibling_reason": "one site"}]),
                  encoding="utf-8")
    ps.record("L4", counts={"fixes": 1}, output=str(l4), root=repo)
    ps.record("L5", detail="green", root=repo)
    ps.record("L5.4", source="tool", root=repo)


def _layers(repo: Path) -> dict:
    state = ps.load(repo)
    assert state is not None
    return state.layers


@pytest.fixture
def repo(git_repo, monkeypatch):
    monkeypatch.chdir(git_repo)
    return git_repo


def test_a_p3_fix_that_changes_code_cannot_record_zero_proofs(repo, capsys):
    """BUG (RE-call branch claude/ft4-a2-band, 2026-12-14): every finding of a DEEP run was P3,
    so `verify --no-proofs` recorded L5.6, and a fix that rewrote a string clip reached the
    architect with no test; the clip was wrong.

    Invariant: on STANDARD and DEEP a fix whose diff changes code owes a RED proof whatever its
    priority, so zero proofs are refused and the fix is named.
    Red 2026-12-14: mutation of `_code_unproven` in `cca_tautology_check` returning `[]` at its
    first line; failed at `assert ... == 2` (L5.6 recorded with 0 proofs).
    """
    _through_l5(repo, CODE)
    assert tc.main(["verify", "--no-proofs", "--record"]) == 2
    assert "FIX-001 change code" in capsys.readouterr().err
    assert "L5.6" not in _layers(repo)


def test_a_fix_of_comments_and_docstrings_owes_no_proof(repo):
    """Negative control and invariant: a fix that changes only a docstring and a comment
    changes no code, so a P3 run records L5.6 with zero proofs as before.

    Red 2026-12-14: mutation of `_changes_code` in `fixaudit` returning `True` at its first
    line; failed at `assert ... == 0`.
    """
    _through_l5(repo, DOCS)
    assert tc.main(["verify", "--no-proofs", "--record"]) == 0
    assert _layers(repo)["L5.6"]["status"] == "done"


def test_a_red_proof_of_another_fix_does_not_cover_a_code_fix(repo, monkeypatch, capsys):
    """Invariant: the proofs given must name each code fix by its fix or finding id; a proof
    keyed to anything else leaves the fix unproven, and a RED proof keyed to it records.

    Red 2026-12-14: mutation of the `if code:` refusal in `cca_tautology_check._record`, the
    one recorder every L5.6 path calls, to `if False:`; failed at the first `assert ... == 2`.
    """
    monkeypatch.setattr(tc, "_run_one", lambda nodeid, extra, python: (tc.RED, ""))
    (repo / "test_clip.py").write_text("def test_clip():\n    pass\n", encoding="utf-8")
    _through_l5(repo, CODE)
    assert tc.main(["verify", "--proof", "FIX-009=test_clip.py::test_clip", "--record"]) == 2
    assert "FIX-001 change code and no proof names" in capsys.readouterr().err
    assert tc.main(["verify", "--proof", "FIX-001=test_clip.py::test_clip", "--record"]) == 0
    assert _layers(repo)["L5.6"]["status"] == "done"


def test_a_fast_run_is_not_asked(repo):
    """Invariant: FAST owes no L5.6, so the rule holds only on STANDARD and DEEP (LITE keeps
    its own, stricter rule).

    Red 2026-12-14: mutation of `state.tier not in ("STANDARD", "DEEP")` in `_code_unproven` to
    `state.tier not in ("STANDARD", "DEEP", "FAST")`; failed at `assert ... == 0`.
    """
    _through_l5(repo, CODE, tier="FAST")
    assert tc.main(["verify", "--no-proofs", "--record"]) == 0


def test_the_prompt_owes_a_red_to_green_test_for_every_code_fix():
    """Invariant: Step 4, Step 5.6 and the deferred pass's D.6 tell the orchestrator that every
    fix changing code owes a red to green test whatever its priority, so the fixer writes the
    test the tool will ask for.

    Red 2026-12-14: the audit-fix.md text of 4758d59, which owed the test to CONFIRMED P1s
    only; failed at `assert "Every fix that changes code" in step4`.
    """
    from test_pipeline_prose import PIPELINE

    def flat(start: str, end: str, text: str = PIPELINE) -> str:
        return " ".join(text[text.find(start):text.find(end)].split())

    step4 = flat("## Step 4:", "## Step 5:")
    assert "Every fix that changes code" in step4
    assert "whatever its priority" in step4
    assert "parked" in step4
    step56 = flat("## Step 5.6", "## Step 6:")
    assert "every fix that changes code" in step56
    second = PIPELINE[PIPELINE.find("## Second Pass"):]
    d6 = flat("**D.6 Step 5.6.**", "**D.7 Step 6.**", second)
    assert "no fix in it changes code" in d6
