"""Every fix that changes code owes a RED proof at L5.6, whatever its finding's priority."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import append_ledger, findings_output, plan_output, verdicts_output, write_output

from cca_checks import pipeline_state as ps
from cca_checks import run_record, run_start
from cca_checks.plugin.tools import cca_tautology_check as tc

BEFORE = 'def clip(s):\n    """Clip to 63."""\n    return s[:63]\n'
CODE = 'def clip(s):\n    """Clip to 63."""\n    return s.encode()[:63].decode("utf-8", "ignore")\n'
DOCS = 'def clip(s):\n    """Clip to 63 characters."""\n    # one comment more\n    return s[:63]\n'


def _through_l5(repo: Path, after: str, tier: str = "DEEP",
                fixes: tuple[tuple[str, str], ...] = (("FIX-001", "clip.py"),)) -> None:
    """A run whose only finding is P3, recorded through L5.4 with clip.py changed to `after`;
    `fixes` gives each L4 fix and the file it lists, all of them answering F-1."""
    (repo / "clip.py").write_text(BEFORE, encoding="utf-8")
    state = run_start.start(tier, root=repo)
    run_record.record("L1", detail="6 auditors", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": 1},
                      output=findings_output(repo, 1, priorities={"F-1": "P3"}), root=repo)
    append_ledger(repo, state.run_id, 1)
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=1), root=repo)
    run_record.record("L2.6", detail="0 cells", source="tool", root=repo)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(repo, to_fix=1), root=repo)
    tc.cmd_snapshot([Path("clip.py")], tc.DEFAULT_SNAPDIR)
    (repo / "clip.py").write_text(after, encoding="utf-8")
    l4 = repo / ".claude" / "audits" / "out" / "L4.json"
    l4.parent.mkdir(parents=True, exist_ok=True)
    l4.write_text(json.dumps([{"fix_id": fix, "finding": "F-1", "files": [file],
                               "sibling_patterns": [], "sibling_reason": "one site"}
                              for fix, file in fixes]), encoding="utf-8")
    run_record.record("L4", counts={"fixes": len(fixes)}, output=str(l4), root=repo)
    run_record.record("L5", detail="green", root=repo)
    run_record.record("L5.4", source="tool", root=repo)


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


SHARED = (("FIX-001", "clip.py"), ("FIX-002", "clip.py"))
PROVE_2 = ["verify", "--proof", "FIX-002=test_clip.py::test_clip", "--record"]


@pytest.fixture
def red(repo, monkeypatch):
    monkeypatch.setattr(tc, "_run_one", lambda nodeid, extra, python: (tc.RED, ""))
    (repo / "test_clip.py").write_text("def test_clip():\n    pass\n", encoding="utf-8")
    return repo


def test_a_parked_fix_sharing_a_file_is_recorded_beside_the_live_proofs(red):
    """BUG (RE-call hunt 20261214T204039Z, 2026-12-15): FIX-001 was parked and reverted, but it
    shares recall/schema.py with three proved fixes, so L5.6 demanded a proof no reverted fix
    can have, and the run could not finish.

    Invariant: `--parked-fix` excuses a fix whose changed files all belong to fixes proved RED,
    and L5.6 names the parked fix and its finding for the architect.
    Red 2026-12-15, mutations in `cca_tautology_check`: `live = fixes` in `_code_unproven`,
    failed at `assert ... == 0` (2 == 0); `if excused:` in `_record` to `if False:`, failed at
    the `detail` assertion.
    """
    _through_l5(red, CODE, fixes=SHARED)
    assert tc.main(PROVE_2) == 2
    assert tc.main([*PROVE_2, "--parked-fix", "FIX-001"]) == 0
    entry = _layers(red)["L5.6"]
    assert entry["status"] == "done"
    assert "parked without a proof: FIX-001 (F-1)" in entry["detail"]


def test_a_parked_fix_whose_own_file_still_changed_is_refused(red, capsys):
    """Invariant: a changed code file that only the parked fix lists means it was not reverted,
    so `--parked-fix` cannot carry unproved code past L5.6.
    Red 2026-12-15: mutation `in held and left` to `in held and False` in `_code_unproven`;
    failed at `assert ... == 2` (0 == 2).
    """
    _through_l5(red, CODE, fixes=(("FIX-001", "clip.py"), ("FIX-002", "other.py")))
    assert tc.main([*PROVE_2, "--parked-fix", "FIX-001"]) == 2
    assert "FIX-001 is still in the tree (clip.py)" in capsys.readouterr().err
    assert "L5.6" not in _layers(red)


@pytest.mark.parametrize("parked, why", [
    ("FIX-009", "L4 lists no fix FIX-009"),
    ("FIX-002", "FIX-002 is both parked and proved"),
])
def test_a_parked_fix_must_be_a_listed_fix_with_no_proof(red, capsys, parked, why):
    """Invariant: a mistyped id, or a fix also claimed as proved, is refused by name.
    Red 2026-12-15, mutations in `_code_unproven`: `held` cut to the listed ids, failed at
    `assert ... == 2` for FIX-009 (0 == 2); `if fix_id in claimed:` to `if False:`, failed at
    `assert why in ...` for FIX-002.
    """
    _through_l5(red, CODE, fixes=SHARED)
    assert tc.main([*PROVE_2, "--parked-fix", "FIX-001", "--parked-fix", parked]) == 2
    assert why in capsys.readouterr().err


def test_the_prompts_let_a_declared_parked_p1_through_the_architect():
    """Invariant: Step 5.6 names `--parked-fix`, and both architect texts say a finding parked
    in L5.6 is not an orphan while a hunk of its fix left in the diff is REVISE.
    Red 2026-12-15 against the prompts of 08a9033; failed at
    `assert "--parked-fix" in step56`.
    """
    from test_pipeline_prose import PIPELINE, ROOT

    step56 = PIPELINE[PIPELINE.find("## Step 5.6"):PIPELINE.find("## Step 6:")]
    assert "--parked-fix" in step56
    agent = (ROOT / "cca_checks/plugin/agents/cca-architect-reviewer.md").read_text("utf-8")
    for text in (PIPELINE[PIPELINE.find("## Step 6:"):], agent):
        flat = " ".join(text.split())
        assert "A finding parked in L5.6 is not an orphan" in flat
        assert "a hunk of a parked fix left in the diff" in flat


def test_the_prompt_owes_a_red_to_green_test_for_every_code_fix():
    """Invariant: Step 4, Step 5.6 and the deferred pass's D.6 tell the orchestrator that every
    fix changing code owes a red to green test whatever its priority, so the fixer writes the
    test the tool will ask for.

    Red 2026-12-14: the audit-fix.md text of 4758d59, which owed the test to CONFIRMED P1s
    only; failed at `assert "Every fix that changes code" in step4`.
    Red 2026-12-25 for the D.6 assertion: with "no fix that changes code" cut to "no P1" there.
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
    assert "`to_fix` holds no fix that changes code" in d6
