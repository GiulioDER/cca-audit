"""The files the commit guard is made of: `cca_pipeline_guard.py` and the `cca_guard_*.py` parts.

An upgrade can leave a new guard beside an old, absent or broken part. The guard then cannot read
a command, so while a run is open it refuses every command it cannot show to be harmless.
"""

from __future__ import annotations

import ast
import json
import pathlib
import shutil
import subprocess
import sys

import pytest

from cca_checks import pipeline_state as ps
from cca_checks import run_start
from cca_checks.plugin import installer
from cca_checks.plugin.cli import main as cli_main

HOOKS = pathlib.Path(__file__).resolve().parents[1] / "cca_checks" / "plugin" / "hooks"
PARTS = sorted(path.name for path in HOOKS.glob("cca_guard_*.py"))


def _copy(tmp_path_factory) -> pathlib.Path:
    hooks = tmp_path_factory.mktemp("hooks")
    for path in HOOKS.glob("cca_*.py"):
        shutil.copy(path, hooks)
    return hooks


def _run(hooks: pathlib.Path, cwd: pathlib.Path, command: str,
         tool: str = "Bash") -> subprocess.CompletedProcess:
    """The guard as Claude Code runs it: a process of its own, the payload on stdin."""
    payload = {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}
    return subprocess.run([sys.executable, str(hooks / "cca_pipeline_guard.py")],
                          input=json.dumps(payload), cwd=cwd, capture_output=True, text=True)


def test_there_are_parts():
    """The parametrized tests below run over this list, so it may not be empty."""
    assert PARTS == ["cca_guard_bash.py", "cca_guard_paths.py", "cca_guard_powershell.py",
                     "cca_guard_programs.py", "cca_guard_shell.py", "cca_guard_walk.py",
                     "cca_guard_words.py"]


@pytest.mark.parametrize("part", PARTS)
def test_a_missing_part_refuses_a_commit_only_while_a_run_is_open(
    git_repo, tmp_path_factory, part
):
    """Invariant: without one of its parts the guard exits 2 on a commit when a run is open and 0
    when none is. Failure mode: the load raises at import, the process exits 1, and Claude Code
    lets the commit through.

    Red 2026-12-29: `_decide` returning 0 when a part is missing failed all seven at the exit 2
    assert (0 == 2); `_decide_unread` refusing without looking for a run failed all seven at the
    exit 0 assert (2 == 0).
    """
    hooks = _copy(tmp_path_factory)
    (hooks / part).unlink()
    assert _run(hooks, git_repo, "git commit -m x").returncode == 0
    run_start.start("FAST", root=git_repo)
    refused = _run(hooks, git_repo, "git commit -m x")
    assert refused.returncode == 2, refused.stderr
    assert "could not be loaded" in refused.stderr and part in refused.stderr


@pytest.mark.parametrize("text", [
    "",                                 # an old part: it loads, and lacks a name the guard needs
    "raise RuntimeError('boom')\n",
    "def broken(:\n",
])
def test_an_old_or_broken_part_refuses_a_commit_while_a_run_is_open(
    git_repo, tmp_path_factory, text
):
    """Invariant: a part that is there and cannot be used refuses like a missing one.

    Red 2026-12-29: with only ImportError and OSError caught around the loads, all three failed at
    the exit 2 assert (the process ended with a traceback and exit 1).
    """
    hooks = _copy(tmp_path_factory)
    (hooks / "cca_guard_walk.py").write_text(text, encoding="utf-8")
    run_start.start("FAST", root=git_repo)
    refused = _run(hooks, git_repo, "git commit -m x")
    assert refused.returncode == 2, refused.stderr
    assert "could not be loaded" in refused.stderr


@pytest.mark.parametrize("command,code", [
    ("cca-audit install --target .", 0),
    ('python -m cca_checks pipeline abort --reason "broken install"', 0),
    ("ls -la src && cat notes.md", 0),
    ("git status", 2),                  # not a commit, and not shown to be harmless
    ("g\"i\"t co''mmit -m x", 2),
    ("g\\it com\\\nmit -m x", 2),
    ("GIT Commit", 2),
    ("$X $Y", 2),
    ("$'\\x67it' $'\\x63ommit'", 2),
    ("g`echo i`t c?mmit", 2),
    ("pwsh -e ZwBpAHQAIABjAG8AbQBtAGkAdAA=", 2),
    ("g\u2018i\u2019t c\u2018ommi\u2019t", 2),  # PowerShell reads curly quotes as quotes
])
def test_without_its_parts_the_guard_allows_only_plain_commands(
    git_repo, tmp_path_factory, command, code
):
    """Invariant: a command that may hide a commit is refused, and the commands that repair the
    install or retire the run are not, or the session could not get out of this state.

    Red 2026-12-29, each at the exit code assert: without the `_PLAIN` test the four commands that
    expand or use curly quotes gave 0; without the `_NAMED` test the five that spell a name gave 0;
    with every command refused, the three allowed ones gave 2.
    """
    hooks = _copy(tmp_path_factory)
    (hooks / "cca_guard_words.py").unlink()
    run_start.start("FAST", root=git_repo)
    result = _run(hooks, git_repo, command)
    assert result.returncode == code, result.stderr


@pytest.mark.parametrize("command", [
    "'gi'+'t com'+'mit -m x' | iex",
    "Get-Content step.txt | Invoke-Expression",
])
def test_without_its_parts_the_guard_refuses_text_powershell_would_run(
    git_repo, tmp_path_factory, command
):
    """Invariant: a pipe into `Invoke-Expression` can run a commit that nothing spells, and the
    whole guard refuses it, so the guard without its parts does too.

    Red 2026-12-29: before `iex` and `invoke-expression` joined `_NAMED`, both failed at the assert
    (0 == 2).
    """
    hooks = _copy(tmp_path_factory)
    (hooks / "cca_guard_words.py").unlink()
    run_start.start("FAST", root=git_repo)
    assert _run(hooks, git_repo, command, "PowerShell").returncode == 2


@pytest.mark.parametrize("form", ["cd {} && git commit -m x", "git -C '{}' commit -m x"])
def test_without_its_parts_the_guard_sees_a_run_in_a_directory_the_command_names(
    git_repo, tmp_path_factory, monkeypatch, form
):
    """Invariant: a run that the registry does not list, in the repository a command names, still
    refuses the commit, and the same command is allowed once that run is gone.

    Red 2026-12-29: before `_named_directories`, both failed at the first assert (0 == 2).
    """
    hooks = _copy(tmp_path_factory)
    (hooks / "cca_guard_words.py").unlink()
    session = tmp_path_factory.mktemp("session")
    monkeypatch.setenv("CCA_RUN_REGISTRY", str(session / "registry.json"))
    run_start.start("FAST", root=git_repo)
    (session / "registry.json").unlink()
    command = form.format(git_repo.as_posix())
    assert _run(hooks, session, command).returncode == 2
    ps.state_path(git_repo).unlink()
    assert _run(hooks, session, command).returncode == 0


def test_every_file_loads_its_parts_by_the_same_function():
    """The loader is repeated in each file that needs a part, since a shared one would itself have
    to be loaded. Invariant: the copies do not drift apart.

    Red 2026-12-29: `cca_guard_bash.py` loading without the `sys.modules` entry failed at the last
    assert (2 == 1).
    """
    copies = {
        path.name: ast.dump(node)
        for path in HOOKS.glob("cca_*.py")
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "_load_part"
    }
    assert "cca_pipeline_guard.py" in copies and len(copies) == 6
    assert len(set(copies.values())) == 1, sorted(copies)


def test_the_installer_knows_every_hook_file(tmp_path, capsys):
    """Invariant: the stale copy warning and the `--print-hook` check cover each file that ships.
    Failure mode: a part added to the hooks and not to the list goes stale with nothing said.

    Red 2026-12-29: `HOOK_FILES` without `cca_guard_words.py` failed at the first assert; the stale
    copy warning on the three files it named before failed at the second; `--print-hook` on the
    first three files failed at the last.
    """
    assert sorted(installer.HOOK_FILES) == sorted(name for name, _ in installer.iter_hooks())
    stale = tmp_path / ".claude" / "hooks"
    stale.mkdir(parents=True)
    for part in PARTS:
        (stale / part).write_text("old\n", encoding="utf-8")
    warned = "\n".join(installer.stale_copies(tmp_path, user_dir=tmp_path / "none"))
    assert [part for part in PARTS if part not in warned] == []
    for part in PARTS:
        (stale / part).unlink()
    assert cli_main(["install", "--print-hook", "--target", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert [part for part in PARTS if part not in err] == []
