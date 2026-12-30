"""A fix is made after the plan for it is recorded: one made earlier would be in the tree every fix
is measured from, so the fix audit would not see it.

Red 2026-12-30 for each test that is no control and records no red of its own: with
`cca_checks/run_record.py` of commit 7a4bf0b they failed at "DID NOT RAISE RecordRefused".
Two failed otherwise. The case `now` of `test_an_unknown_tree_is_never_taken_for_the_start` was
refused there with another reason, and failed at "Regex pattern did not match".
`test_a_file_outside_the_runs_directory_is_named` calls `_refuse_early_edits`, which that commit
does not have, so its red is a mutation of that function: with `--no-relative` taken out, the
refusal named no file, and the test failed at "Regex pattern did not match".
"""

from __future__ import annotations

import pathlib
import re

import pytest
from conftest import append_ledger, findings_output, verdicts_output, write_output
from test_fix_runs import (
    closed_audit,
    deferred_through_l26,
    edit,
    git,
    plan,
    publish,
    record_l4,
    start_fix,
    through_l26,
)

from cca_checks import fixaudit, queue_steps, run_close, run_record, run_start
from cca_checks import pipeline_state as ps
from cca_checks.property_check import run_properties
from cca_checks.repro_runner import run_repro

FP_CHECK = (pathlib.Path(__file__).resolve().parents[1]
            / "cca_checks/plugin/agents/cca-fp-check.md").read_text(encoding="utf-8")


def owed_verdict(repo):
    """The fix run `fix-F-1` of a finding whose file changed since the audit, so it owes L2.5."""
    publish(repo)
    closed_audit(repo)
    (repo / "app.py").write_text("x = 9\n", encoding="utf-8")
    git(repo, "commit", "-qam", "someone else's change")
    publish(repo)
    assert set(start_fix(repo).layers) == {"L1", "L2"}


def judge(repo, verdict="confirmed"):
    """Record L2.5 of the open fix run, with `verdict` for its finding."""
    counts = {"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0, verdict: 1}
    return run_record.record("L2.5", counts=counts, output=verdicts_output(repo, **{verdict: 1}),
                             root=repo)


def recorded(repo) -> dict:
    state = ps.load(repo)
    assert state is not None
    return state.layers


@pytest.mark.parametrize("verdict", ["confirmed", "stale", "uncertain"])
def test_a_fix_made_before_its_verdict_is_refused(git_repo, verdict):
    owed_verdict(git_repo)
    ledger = {"confirmed": "CONFIRMED", "stale": "STALE", "uncertain": "UNCERTAIN"}[verdict]
    append_ledger(git_repo, "fix-F-1", 1, verdict=ledger)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L2.5 cannot be recorded.*app.py"):
        judge(git_repo, verdict)
    assert set(recorded(git_repo)) == {"L1", "L2"}


def undo(repo):
    """Undo `edit` by hand and unstage it, as a refusal says."""
    app = repo / "app.py"
    app.write_text(app.read_text(encoding="utf-8").replace("# half a fix\n", ""), encoding="utf-8")
    git(repo, "reset", "-q", "--", "app.py")


def test_following_the_refusal_ends_in_a_fix_that_is_measured(git_repo):
    """Invariant: the way out works with the ledger row written and the early fix staged."""
    owed_verdict(git_repo)
    append_ledger(git_repo, "fix-F-1", 1, verdict="STALE")
    edit(git_repo)
    git(git_repo, "add", "app.py")
    with pytest.raises(ps.RecordRefused, match="pipeline abort.*/audit-fix continue"):
        judge(git_repo, "stale")
    undo(git_repo)
    assert git(git_repo, "status", "--porcelain") == ""
    run_close.abort("fixed too early", root=git_repo)
    queue_steps.refresh(git_repo)
    run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=git_repo)
    append_ledger(git_repo, "again", 1)
    judge(git_repo)
    edit(git_repo)
    state = record_l4(git_repo, "F-1")
    tree = ps.current_tree(state, git_repo)
    assert tree is not None
    assert [h.path for h in fixaudit.fix_hunks(git_repo, state.prefix_tree, tree)[0]] == ["app.py"]


def test_the_refusal_names_every_file_that_differs(git_repo):
    owed_verdict(git_repo)
    append_ledger(git_repo, "fix-F-1", 1)
    (git_repo / "test_new.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (git_repo / "app.py").unlink()
    with pytest.raises(ps.RecordRefused, match=r"app\.py, test_new\.py"):
        judge(git_repo)


def test_a_finding_is_not_judged_again_over_its_fix(git_repo):
    """Invariant: the verdict of a fix run is about the code the fix starts from, also when the
    plan was carried over from the audit."""
    closed_audit(git_repo)
    start_fix(git_repo)
    append_ledger(git_repo, "fix-F-1", 1, verdict="STALE")
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L2.5 cannot be recorded"):
        judge(git_repo, "stale")
    git(git_repo, "checkout", "--", "app.py")
    assert "L2.5" in judge(git_repo, "stale").layers


def deferred_run(repo):
    """The deferred run `second`, up to its plan, with one confirmed P3 finding."""
    publish(repo)
    deferred_through_l26(repo, ["P3"])


def test_a_deferred_run_refuses_a_fix_made_before_the_plan(git_repo):
    deferred_run(git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded: app.py"):
        plan(git_repo, to_fix=["F-1"])
    assert "L3" not in recorded(git_repo)
    assert git(git_repo, "branch", "--show-current") == "master"
    undo(git_repo)
    plan(git_repo, to_fix=["F-1"])
    edit(git_repo)
    assert "L4" in record_l4(git_repo, "F-1").layers


def test_a_deferred_run_does_not_judge_an_early_fix(git_repo):
    """Invariant: no verdict of a deferred run is about code that already holds a fix."""
    deferred_run(git_repo)
    before = recorded(git_repo)
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L2.5 cannot be recorded: app.py"):
        judge(git_repo)
    assert recorded(git_repo) == before


def test_the_property_file_of_a_numeric_check_is_no_early_fix(git_repo):
    """Invariant: the file fp-check is told to write for `numeric`, and to keep, does not refuse the
    verdict it was written for.

    Red 2026-12-30: with `cca-fp-check.md` of commit cf02b62, whose command names
    `t_<ID>_props.py`, `judge` raised "RecordRefused: L2.5 cannot be recorded: t_F-1_props.py
    changed since this run started".
    """
    command = re.search(r"cca_checks numeric --finding-id <ID> --test ([^\s`]+)", FP_CHECK)
    assert command is not None
    deferred_run(git_repo)
    props = git_repo / command.group(1).replace("<ID>", "F-1")
    props.parent.mkdir(parents=True, exist_ok=True)
    props.write_text("def test_property(): pass\n", encoding="utf-8")
    assert "L2.5" in judge(git_repo).layers
    assert props.is_file()


REPRO = "from target import rate\n\n\ndef test_rate():\n    rate(0)\n"
PROPS = """from hypothesis import given, strategies as st

from cca_checks.hypo import cca_settings
from cca_checks.properties import assert_monotonic_in
from target import rate


@cca_settings
@given(x=st.floats(1, 9))
def test_rate_rises(x):
    assert_monotonic_in(rate, (x,), index=0, direction="increasing", delta=0.5)
"""


@pytest.mark.parametrize("check", ["repro", "numeric"])
def test_running_the_target_for_a_verdict_is_no_early_fix(git_repo, monkeypatch, check):
    """Invariant: the checks that run the target's code leave the tree as the run started from it.

    Red 2026-12-30: with `cca_checks/repro_runner.py` and `cca_checks/property_check.py` of commit
    7bc26f5, `judge` raised "RecordRefused: L2.5 cannot be recorded:", naming
    `__pycache__/target.cpython-312.pyc` for both checks and the `.pyc` of the test too for `repro`.
    """
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.chdir(git_repo)
    (git_repo / "target.py").write_text("def rate(x):\n    return 1 / x\n", encoding="utf-8")
    git(git_repo, "add", "target.py")
    git(git_repo, "commit", "-qm", "the target")
    deferred_run(git_repo)
    if check == "repro":
        test = git_repo / "t_F-1.py"
        test.write_text(REPRO, encoding="utf-8")
        verdict = run_repro("F-1", test.name, "ZeroDivisionError")
        test.unlink()
    else:
        props = git_repo / ".claude/audits/out/t_F-1_props.py"
        props.parent.mkdir(parents=True, exist_ok=True)
        props.write_text(PROPS, encoding="utf-8")
        verdict = run_properties("F-1", str(props))
    assert verdict.verdict == "CONFIRMED", verdict.evidence
    assert "L2.5" in judge(git_repo).layers


def test_a_file_outside_the_runs_directory_is_named(git_repo):
    """Invariant: git's `diff.relative` does not hide a changed file from a run in a subdirectory."""
    owed_verdict(git_repo)
    git(git_repo, "config", "diff.relative", "true")
    sub = git_repo / "sub"
    sub.mkdir()
    state = ps.load(git_repo)
    assert state is not None
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="app.py"):
        run_record._refuse_early_edits("L2.5", state, ps.current_tree(state, git_repo), sub)


def test_a_start_tree_that_is_no_object_id_never_reaches_git(git_repo):
    """Invariant: a `base_tree` that git would read as an option is refused, and git never sees it.

    Red 2026-12-30: with the object id check of `base` in `_refuse_early_edits` reduced to
    `if tree and base:`, failed at `victim.read_text(...) == "keep me"`: git had written
    `victim.txt` and a NUL into it.
    """
    deferred_run(git_repo)
    victim = git_repo / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    state = ps.load(git_repo)
    assert state is not None
    state.base_tree = "--output=victim.txt"
    ps._write(state, git_repo)
    with pytest.raises(ps.RecordRefused) as refused:
        plan(git_repo, to_fix=["F-1"])
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert "could not be compared" in str(refused.value)


def test_a_moved_submodule_is_named(git_repo):
    """Invariant: git's `diff.ignoreSubmodules` does not hide a moved submodule from the refusal.

    Red 2026-12-30: with `--ignore-submodules=none` taken out of the diff call of
    `_refuse_early_edits`, failed at "Regex pattern did not match": the refusal named no file.
    """
    (git_repo / "sub").mkdir()
    git(git_repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    git(git_repo, "commit", "-qm", "a submodule")
    deferred_run(git_repo)
    git(git_repo, "config", "diff.ignoreSubmodules", "all")
    git(git_repo, "update-index", "--cacheinfo", f"160000,{'2' * 40},sub")
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded: sub changed since"):
        plan(git_repo, to_fix=["F-1"])


def test_no_git_command_is_given_to_undo_an_early_edit(git_repo):
    """Invariant: the refusal gives no git command, and says to ask the user about their own change.
    One that rewrites a file discards the user's lines in it, and one that lists changes would not
    compare as the gate does.

    Red 2026-12-30: with "`git restore --source <tree> --staged --worktree -- <file>` puts a file
    back" in place of "Undo this run's own edits to them by hand" in `_refuse_early_edits`, failed
    at `re.findall(...) == []`.
    """
    deferred_run(git_repo)
    edit(git_repo, "# the user's own line\n")
    edit(git_repo)
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded: app.py") as refused:
        plan(git_repo, to_fix=["F-1"])
    assert re.findall(r"`git [^`]*`", str(refused.value)) == []
    assert "ask the user" in str(refused.value)


def test_a_change_the_user_committed_has_a_way_out(git_repo):
    """Invariant: the exit L3 names for a change that stays on the branch ends in a recorded plan.

    Red 2026-12-30: with the abort taken out of L3's closing sentence in `_refuse_early_edits`,
    failed at "Regex pattern did not match": the refusal named no `pipeline abort`.
    """
    deferred_run(git_repo)
    edit(git_repo, "# the user's own line\n")
    git(git_repo, "commit", "-qam", "the user's own work")
    publish(git_repo)
    with pytest.raises(ps.RecordRefused, match="L3 cannot be recorded: app.py.*pipeline abort"):
        plan(git_repo, to_fix=["F-1"])
    run_close.abort("the code moved on", root=git_repo)
    run_start.start("STANDARD", "DEFERRED", parent="parent", run_id="again", root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    run_record.record("L2", counts={"unique": 1}, root=git_repo,
                      output=findings_output(git_repo, 1, priorities={"F-1": "P3"}))
    append_ledger(git_repo, "again", 1)
    judge(git_repo)
    run_record.record("L2.6", detail="0 cells", source="tool", root=git_repo)
    assert "L3" in plan(git_repo, to_fix=["F-1"]).layers


@pytest.mark.parametrize("lost", ["start", "now"])
def test_an_unknown_tree_is_never_taken_for_the_start(git_repo, monkeypatch, lost):
    deferred_run(git_repo)
    state = ps.load(git_repo)
    assert state is not None
    if lost == "start":
        state.base_tree = None
        ps._write(state, git_repo)
    else:
        monkeypatch.setattr(ps.core, "fingerprint", lambda _: None)
    with pytest.raises(ps.RecordRefused, match="could not be compared"):
        plan(git_repo, to_fix=["F-1"])


def test_l3_recorded_again_over_the_fixes_keeps_the_first_tree(git_repo):
    """Control, green before and after: once the plan is recorded, its fixes may be in the tree when
    it is recorded again, and are still measured from the start."""
    deferred_run(git_repo)
    plan(git_repo, to_fix=["F-1"])
    edit(git_repo)
    state = plan(git_repo, to_fix=["F-1"])
    assert state.prefix_tree == state.base_tree


def test_an_audit_over_uncommitted_work_is_planned(git_repo):
    """Control, green before and after: neither work that was uncommitted at the start nor an edit
    the user makes during the audit refuses the plan of a run that fixes nothing itself."""
    edit(git_repo, "# the user's own work\n")
    through_l26(git_repo, ["P2"])
    edit(git_repo, "# more of it\n")
    assert "L3" in plan(git_repo, queue=["F-1"]).layers
