"""Only the fixer agent edits the code under an open run: the guard on the edit tools."""

from __future__ import annotations

import io
import json
import pathlib

from conftest import findings_output, load_hook, plan_output, verdicts_output, write_output

from cca_checks import plugin, run_close, run_pause, run_record, run_start

guard = load_hook("cca_pipeline_guard.py")


def _edit(monkeypatch, repo, path, agent_type=None, tool="Edit", key="file_path") -> int:
    """The guard's exit code for one edit tool call, as Claude Code sends it."""
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(repo),
               "tool_input": {key: str(path)}}
    if agent_type is not None:
        payload["agent_type"] = agent_type
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    return guard.main()


def _through_l3(repo, run_id=""):
    run_start.start("FAST", root=repo, run_id=run_id)
    run_record.record("L1", detail="3 auditors", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": 1}, output=findings_output(repo, 1), root=repo)
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=1), root=repo)
    run_record.record("L3", counts={"to_fix": 1}, output=plan_output(repo, to_fix=1), root=repo)


def test_the_orchestrator_cannot_apply_a_fix_and_the_fixer_can(monkeypatch, capsys, git_repo):
    """BUG: the 2026-12-13 opencode run's orchestrator applied the fix itself.

    Invariant: with a run open past L3, an Edit of the code under audit from the session itself
    (no `agent_type`, as Claude Code 2.1.337 sends it) or from any other agent is refused with
    the rule named; the same edit from the `fixer` agent is allowed.
    Red 2026-12-13: mutation of `if agent_type.rsplit(":", 1)[-1] != FIXER_TYPE:` in
    `cca_gate_core.edit_reasons` to `if False:`; failed at `assert ... == 2` (the session's own
    edit was allowed).
    """
    _through_l3(git_repo)
    target = git_repo / "app.py"
    assert _edit(monkeypatch, git_repo, target) == 2
    assert "only the fixer agent edits" in capsys.readouterr().err
    assert _edit(monkeypatch, git_repo, target, agent_type="general-purpose") == 2
    assert _edit(monkeypatch, git_repo, target, agent_type="fixer") == 0


def test_every_edit_tool_and_a_new_directory_are_covered(monkeypatch, git_repo):
    """Invariant: Write, MultiEdit and NotebookEdit (by `notebook_path`) are judged as Edit is,
    a file in a directory that does not exist yet included.

    Red 2026-12-13: mutation dropping `"NotebookEdit": "notebook_path"` from `_EDIT_TOOLS`;
    failed at the NotebookEdit `assert ... == 2`.
    """
    _through_l3(git_repo)
    new = git_repo / "pkg" / "sub" / "new.py"
    assert _edit(monkeypatch, git_repo, new, tool="Write") == 2
    assert _edit(monkeypatch, git_repo, "app.py", tool="MultiEdit") == 2
    assert _edit(monkeypatch, git_repo, git_repo / "n.ipynb", tool="NotebookEdit",
                 key="notebook_path") == 2


def test_the_runs_own_files_stay_writable(monkeypatch, git_repo):
    """Invariant: the orchestrator writes under `.claude/audits/` (layer outputs, repro tests)
    at any layer.

    Red 2026-12-13: mutation removing the `EXCLUDED` early return in `edit_reasons`; failed at
    `assert ... == 0`.
    """
    run_start.start("FAST", root=git_repo)
    out = git_repo / ".claude" / "audits" / "out" / "L1.json"
    assert _edit(monkeypatch, git_repo, out, tool="Write") == 0


def test_the_fixer_waits_for_l3_and_never_edits_a_no_fix_or_paused_run(monkeypatch, capsys,
                                                                     git_repo):
    """Invariant: before L3 has planned the fixes, in a no-fix run, and in a paused run, even
    the fixer's edit is refused.

    Red 2026-12-13: mutation removing the L3 check from `edit_reasons`; failed at the first
    `assert ... == 2`.
    """
    run_start.start("FAST", root=git_repo, run_id="before-l3")
    assert _edit(monkeypatch, git_repo, git_repo / "app.py", agent_type="fixer") == 2
    assert "once L3 has planned" in capsys.readouterr().err
    run_close.abort("next case", root=git_repo)

    run_start.start("FAST", root=git_repo, no_fix=True, run_id="no-fix")
    assert _edit(monkeypatch, git_repo, git_repo / "app.py", agent_type="fixer") == 2
    assert "no-fix run" in capsys.readouterr().err
    run_close.abort("next case", root=git_repo)

    _through_l3(git_repo, run_id="paused")
    run_pause.pause("machine stops", root=git_repo)
    assert _edit(monkeypatch, git_repo, git_repo / "app.py", agent_type="fixer") == 2


def test_no_run_means_no_opinion(monkeypatch, git_repo):
    """Negative control: with no run open the guard allows every edit."""
    assert _edit(monkeypatch, git_repo, git_repo / "app.py") == 0


def test_the_hook_snippet_routes_the_edit_tools_through_the_guard(tmp_path):
    """Invariant: the printed settings wire Edit, Write, MultiEdit and NotebookEdit to the guard.

    Red 2026-12-13: mutation deleting the `Edit|Write|MultiEdit|NotebookEdit` entry from
    `installer.hook_snippet`; failed at `assert edits, tool`.
    """
    import re
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]["PreToolUse"]
    for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        edits = [e for e in snippet if re.fullmatch(e.get("matcher", ""), tool)]
        assert edits, tool
        assert "cca_pipeline_guard.py" in edits[0]["hooks"][0]["command"]


def test_install_warns_about_a_guard_with_no_edit_matcher(tmp_path, monkeypatch):
    """Invariant: settings armed from a snippet older than the Edit entry are reported; the
    current snippet is not.

    Red 2026-12-13: mutation deleting the `_guards_missing(root, "Edit")` warning loop from
    `installer.install`; failed at the first `assert any(...)`.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    snippet = json.loads(plugin.hook_snippet(tmp_path))
    snippet["hooks"]["PreToolUse"] = [e for e in snippet["hooks"]["PreToolUse"]
                                      if "Edit" not in e.get("matcher", "")]
    settings.write_text(json.dumps(snippet), encoding="utf-8")
    assert any("does not cover the Edit and Write tools" in w
               for w in plugin.install(tmp_path).warnings)
    settings.write_text(plugin.hook_snippet(tmp_path), encoding="utf-8")
    assert not any("does not cover the Edit and Write tools" in w
                   for w in plugin.install(tmp_path).warnings)
