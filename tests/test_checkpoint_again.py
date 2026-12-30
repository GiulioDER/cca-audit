"""A finding checkpoint can be saved again after L2.5 is recorded (BUG-006).

In the red proofs, "the old condition" is `or "L2.5" in state.layers` in `checkpoint_finding`.
"""

from __future__ import annotations

import json

from conftest import findings_output, write_output

from cca_checks import checkpoint_gate
from cca_checks.__main__ import main

ROW = {"id": "F-1", "verdict": "CONFIRMED", "evidence": "source review"}


def _cli(capsys, repo, *args) -> tuple[int, dict, str]:
    """The exit code of a pipeline command, what it printed, and the reason of its refusal."""
    code = main(["pipeline", *args, "--root", str(repo)])
    out, err = capsys.readouterr()
    printed = json.loads(out) if out.strip() else {}
    return code, printed, json.loads(err)["reason"] if err.strip() else ""


def _record_l2(capsys, repo) -> None:
    code, _, reason = _cli(capsys, repo, "record", "L2", "--unique", "1", "--output",
                           findings_output(repo, 1))
    assert code == 0, reason


def _save(capsys, repo, row=ROW) -> tuple[int, str]:
    code, _, reason = _cli(capsys, repo, "checkpoint", "F-1", "--output", write_output(repo, row))
    return code, reason


def _record_l25(capsys, repo, row=ROW) -> tuple[int, str]:
    code, _, reason = _cli(capsys, repo, "record", "L2.5", "--confirmed", "1", "--fp", "0",
                           "--uncertain", "0", "--duplicate", "0", "--output",
                           write_output(repo, [row]))
    return code, reason


def _through_checkpoint(capsys, repo, *flags) -> None:
    """A FAST run whose one finding was recorded at L2 and checkpointed."""
    assert _cli(capsys, repo, "start", "--tier", "FAST", *flags)[0] == 0
    assert _cli(capsys, repo, "record", "L1", "--output", write_output(repo))[0] == 0
    _record_l2(capsys, repo)
    checkpoint_gate.checkpoint_finding("F-1", output=write_output(repo, ROW), root=repo)


def _through_l25(capsys, repo, *flags) -> None:
    """A FAST run whose one finding was checkpointed and then recorded at L2.5."""
    _through_checkpoint(capsys, repo, *flags)
    assert _record_l25(capsys, repo) == (0, "")


def _refused_then_renewed(capsys, repo) -> None:
    """L2.5 is refused without a pause and says how to renew F-1; renewed, it is recorded."""
    code, reason = _record_l25(capsys, repo)
    assert code == 2 and "F-1" in reason and "--begin" in reason
    assert _cli(capsys, repo, "status")[1]["paused"] is None
    code, _, reason = _cli(capsys, repo, "checkpoint", "F-1", "--begin")
    assert code == 0, reason
    assert _save(capsys, repo) == (0, "")
    assert _record_l25(capsys, repo) == (0, "")


def test_a_run_that_records_l2_again_renews_its_checkpoints_and_closes(capsys, git_repo):
    """Invariant: after L2 is recorded again, a stale checkpoint can be renewed, L2.5 recorded
    again and the run closed.

    Red 2026-12-30: with checkpoint_gate.py of commit dfa84ac the refusal did not hold `--begin`;
    with only the old condition put back, `checkpoint F-1 --begin` exited 2 at
    `assert code == 0`."""
    _through_l25(capsys, git_repo, "--no-fix")
    _record_l2(capsys, git_repo)
    _refused_then_renewed(capsys, git_repo)
    assert _cli(capsys, git_repo, "close")[0] == 0


def test_a_checkpoint_is_renewed_after_the_tree_changed(capsys, git_repo):
    """Invariant: in a run that fixes, a checkpoint made stale by an edit after L2.5 can be renewed,
    and L2.5 recorded again.

    Red 2026-12-30: with checkpoint_gate.py of commit dfa84ac the refusal did not hold `--begin`;
    with only the old condition put back, `checkpoint F-1 --begin` exited 2 at
    `assert code == 0`."""
    _through_l25(capsys, git_repo)
    (git_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _refused_then_renewed(capsys, git_repo)


def test_the_evidence_of_a_checkpoint_is_corrected_after_l25(capsys, git_repo):
    """Invariant: L2.5 recorded again is held to the checkpointed row, and that row can be replaced
    after L2.5.

    Red 2026-12-30 with checkpoint_gate.py of commit dfa84ac, and with only the old condition put
    back: the save of the corrected row was refused with exit 2."""
    _through_l25(capsys, git_repo)
    corrected = {**ROW, "evidence": "a reproduction"}
    code, reason = _record_l25(capsys, git_repo, corrected)
    assert code == 2 and "changes the checkpointed verdict row" in reason
    assert _save(capsys, git_repo, corrected) == (0, "")
    assert _record_l25(capsys, git_repo, corrected) == (0, "")


def test_a_stale_checkpoint_takes_no_verdict_without_a_fresh_check(capsys, git_repo):
    """Invariant: after L2.5 too, a stale checkpoint takes no verdict before `--begin`.

    Red 2026-12-30 in the same two ways: the refusal did not hold "checkpoint is stale"."""
    _through_l25(capsys, git_repo, "--no-fix")
    _record_l2(capsys, git_repo)
    code, reason = _save(capsys, git_repo)
    assert code == 2 and "checkpoint is stale" in reason


def test_a_first_l25_refused_for_a_stale_checkpoint_names_resume(capsys, git_repo):
    """Invariant: a first L2.5 refused for a stale checkpoint pauses the run, and its reason names
    `pipeline resume`, without which the fresh check it asks for is refused.

    Red 2026-12-30 with the words on `pipeline resume` taken out of the reason: it did not hold
    "pipeline resume"."""
    _through_checkpoint(capsys, git_repo)
    (git_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    code, reason = _record_l25(capsys, git_repo)
    assert code == 2 and "--begin" in reason and "pipeline resume" in reason
    assert _cli(capsys, git_repo, "status")[1]["paused"]["reason"] == reason
    assert _cli(capsys, git_repo, "resume")[0] == 0
    assert _cli(capsys, git_repo, "checkpoint", "F-1", "--begin")[0] == 0
    assert _save(capsys, git_repo) == (0, "")
    assert _record_l25(capsys, git_repo) == (0, "")


def test_a_run_without_l2_takes_no_checkpoint(capsys, git_repo):
    """Control: a checkpoint belongs to a finding of L2, so a run without L2 refuses it.

    Red 2026-12-30 only on its wording: with checkpoint_gate.py of commit dfa84ac the refusal did
    not hold "recorded L2"; with only the old condition put back it passed."""
    assert _cli(capsys, git_repo, "start", "--tier", "FAST")[0] == 0
    code, _, reason = _cli(capsys, git_repo, "checkpoint", "F-1", "--begin")
    assert code == 2 and "recorded L2" in reason
