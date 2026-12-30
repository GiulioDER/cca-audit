"""`record L2` holds every finding to a place, the `file` and `line` later layers read (BUG-007)."""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import findings_output, verdicts_output, write_output

from cca_checks import pipeline_state as ps
from cca_checks.__main__ import main


def _pipeline(capsys, repo, *args) -> tuple[int, str]:
    """The exit code of a pipeline command and the reason of its refusal."""
    code = main(["pipeline", *args, "--root", str(repo)])
    err = capsys.readouterr().err
    return code, json.loads(err)["reason"] if err.strip() else ""


def _record_l2(capsys, repo, drop=(), **place) -> tuple[int, str]:
    """Record L2 of a new FAST run with the one finding F-1, `place` laid over its fields and the
    fields in `drop` left out."""
    assert _pipeline(capsys, repo, "start", "--tier", "FAST")[0] == 0
    assert _pipeline(capsys, repo, "record", "L1", "--output", write_output(repo))[0] == 0
    [row] = json.loads(pathlib.Path(findings_output(repo, 1)).read_text(encoding="utf-8"))
    row = {k: v for k, v in {**row, **place}.items() if k not in drop}
    return _pipeline(capsys, repo, "record", "L2", "--unique", "1", "--output",
                     write_output(repo, [row]))


@pytest.mark.parametrize(("drop", "place"), [
    (("file",), {}),
    ((), {"file": " "}),
    (("line",), {}),
    ((), {"line": "12"}),
    ((), {"line": True}),
    ((), {"line": -1}),
], ids=["no-file", "blank-file", "no-line", "text-line", "bool-line", "negative-line"])
def test_a_finding_that_names_no_place_is_refused(capsys, git_repo, drop, place):
    """Invariant: `record L2` refuses a finding whose `file` is not a path or whose `line` is not
    an integer of 0 or more, names the finding and both fields, and records nothing.

    Red 2026-12-30 with layer_checks.py of commit 9c974ef: all six cases were recorded
    (`assert 0 == 2`)."""
    code, reason = _record_l2(capsys, git_repo, drop, **place)
    assert code == 2
    assert "F-1" in reason and '"file"' in reason and '"line"' in reason
    assert "L2" not in ps.load(git_repo).layers


def test_line_0_names_the_whole_file(capsys, git_repo):
    """Control: a finding about a whole file has `line` 0 and is recorded."""
    assert _record_l2(capsys, git_repo, line=0) == (0, "")
    assert "L2" in ps.load(git_repo).layers


def test_a_run_whose_stored_l2_predates_places_records_l25(capsys, git_repo):
    """Control: only recording L2 checks the place, so a run that stored its L2 before this rule
    still records L2.5.

    Red 2026-12-30 with `l2_places` called inside `l2_findings`: `record L2.5` refused the stored
    L2."""
    assert _record_l2(capsys, git_repo) == (0, "")
    stored = git_repo / ps.load(git_repo).layers["L2"]["output"]
    rows = json.loads(stored.read_text(encoding="utf-8"))
    stored.write_text(json.dumps([{k: v for k, v in r.items() if k not in ("file", "line")}
                                  for r in rows]), encoding="utf-8")
    assert _pipeline(capsys, git_repo, "record", "L2.5", "--confirmed", "1", "--fp", "0",
                     "--uncertain", "0", "--duplicate", "0", "--output",
                     verdicts_output(git_repo, confirmed=1)) == (0, "")
    assert "L2.5" in ps.load(git_repo).layers
