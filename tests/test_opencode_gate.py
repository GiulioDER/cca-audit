"""The opencode port: its pipeline client, and the gate adapter its plugin calls."""

from __future__ import annotations

import json
import subprocess
import sys

from conftest import make_repo

from cca_checks import pipeline_state as ps
from cca_checks import run_start
from cca_checks.__main__ import main
from cca_checks.plugin import installer


def test_a_run_can_be_started_for_the_opencode_client(git_repo, monkeypatch):
    """`pipeline start --client opencode` opens a run recorded as opencode's.

    Red 2026-12-13: mutation dropping "opencode" from `scope`'s accepted clients in
    `dispatch_receipts`; failed at `assert code == 0` (start refused).
    """
    monkeypatch.chdir(git_repo)
    code = main(["pipeline", "start", "--tier", "FAST", "--client", "opencode"])
    assert code == 0
    assert ps.load(git_repo).client == "opencode"


def _installed(tmp_path):
    """Install the opencode port and return its config directory."""
    config = tmp_path / "opencode"
    installer.install_opencode(config)
    return config


def _gate(config, event: dict) -> subprocess.CompletedProcess:
    """Run the installed adapter as the plugin does: one JSON event on stdin."""
    script = config / "cca-audit" / "hooks" / "cca_opencode_gate.py"
    return subprocess.run([sys.executable, str(script)], input=json.dumps(event),
                          capture_output=True, text=True, encoding="utf-8")


def _shell(config, repo, command: str) -> subprocess.CompletedProcess:
    return _gate(config, {"event": "tool", "tool": "shell", "input": {"command": command},
                          "cwd": str(repo)})


def test_the_install_names_its_roles_by_file_and_denies_what_claude_code_never_gave(tmp_path):
    """Invariant: every role agent is an opencode subagent whose id is its file name
    (`cca-<role>`, which the adapter maps back to the role), without the edit, Code Mode and
    nested subagent tools; the plugin and the command name this install's Python and files.

    Only the fixer, whose Claude Code version has Edit and Write, keeps the edit tools.
    Red 2026-12-13: mutation in `installer.opencode_agent` writing the Claude Code header back
    (`f"mode: subagent..."` became `f"{header}mode: subagent..."`); failed at
    `assert "\\nname:" not in head`. Mutation denying every action whatever the `tools:` line
    (`if granted.isdisjoint(names)` became `if True`); failed at the `cca-fixer.md` edit assert.
    """
    config = _installed(tmp_path)
    for name in installer._REQUIRED_CODEX_AGENT_FILES:
        head = (config / "agents" / name).read_text(encoding="utf-8").split("---\n")[1]
        assert "\nname:" not in head and not head.startswith("name:")
        assert "mode: subagent" in head
        for action in ("execute", "subagent"):
            assert f"action: {action}\n" in head
        assert ("action: edit\n" in head) is (name != "cca-fixer.md"), name
    plugin = (config / "plugins" / "cca-gate.ts").read_text(encoding="utf-8")
    assert f"const PYTHON = {json.dumps(sys.executable)}" in plugin
    command = (config / "commands" / "audit-fix.md").read_text(encoding="utf-8")
    home = (config.resolve() / "cca-audit").as_posix()
    assert f"`{home}/pipeline.md`" in command and (config / "cca-audit" / "pipeline.md").is_file()


def test_a_commit_is_refused_while_the_run_owes_a_layer(tmp_path, git_repo):
    """Invariant: a `git commit` through opencode's shell tool is refused (exit 2, the
    guard's reasons on stderr) while a run is open, and allowed with no run.

    Red 2026-12-13: mutation in `cca_opencode_gate.tool`, `if result.returncode == 2:` became
    `if result.returncode == 3:`; failed at `assert refused.returncode == 2`.
    """
    config = _installed(tmp_path)
    assert _shell(config, git_repo, "git commit -m x").returncode == 0
    run_start.start("FAST", root=git_repo)
    refused = _shell(config, git_repo, "git commit -m x")
    assert refused.returncode == 2
    assert "this commit is blocked" in refused.stderr and "L1" in refused.stderr


def test_a_commit_only_powershell_would_move_to_the_run_is_refused(tmp_path):
    """opencode's shell may be PowerShell, and the plugin cannot know before the call: a
    `Set-Location` only PowerShell follows still meets the run it moves into.

    Invariant: with the session in checkout `a` and a run open in `b`,
    `Set-Location ../b; git commit -m x` is refused. Read as bash it is allowed (bash has no
    Set-Location), so the gate must read it both ways.
    Red 2026-12-13: mutation `_SHELL_TOOLS = ("Bash",)`; failed at `assert ... == 2`.
    """
    config = _installed(tmp_path)
    a, b = tmp_path / "a", tmp_path / "b"
    for repo in (a, b):
        repo.mkdir()
        make_repo(repo, ".claude/\n")
    run_start.start("FAST", root=b)
    assert _shell(config, a, "Set-Location ../b; git commit -m x").returncode == 2


def test_an_l1_auditor_launched_without_the_brief_is_refused(tmp_path, git_repo):
    """Invariant: the subagent tool launching `cca-bug-auditor` before Step 1 built the brief
    is refused, as the Agent matcher refuses it in Claude Code; `cca-fp-check` is not an L1
    auditor and launches.

    Red 2026-12-13: mutation dropping `.removeprefix("cca-")` from `cca_opencode_gate.tool`;
    failed at `assert refused.returncode == 2`.
    """
    config = _installed(tmp_path)
    run_start.start("FAST", root=git_repo)

    def launch(agent):
        return _gate(config, {"event": "tool", "tool": "subagent", "cwd": str(git_repo),
                              "input": {"agent": agent, "prompt": "Audit the diff."}})

    refused = launch("cca-bug-auditor")
    assert refused.returncode == 2 and "prior-bugs brief" in refused.stderr
    assert launch("cca-fp-check").returncode == 0


def test_the_end_of_a_turn_with_the_run_open_sends_back_what_is_owed(tmp_path, git_repo):
    """Invariant: the stop event prints the stop guard's reason (the plugin sends it back to
    the session) while a run is open, and prints nothing with no run.

    Red 2026-12-13: mutation in `cca_opencode_gate.stop`, `decision.get("decision") ==
    "block"` became `== "allow"`; failed at `assert "L1" in held.stdout`.
    """
    config = _installed(tmp_path)
    event = {"event": "stop", "session_id": "ses_1", "cwd": str(git_repo)}
    assert _gate(config, event).stdout.strip() == ""
    run_start.start("FAST", root=git_repo)
    held = _gate(config, event)
    assert held.returncode == 0 and "L1" in held.stdout and "not finished" in held.stdout


def test_the_stop_event_says_it_comes_from_opencode(tmp_path, monkeypatch):
    """Invariant: the adapter tells the stop guard its client, so an unowned Claude Code run
    below the opencode session is another client's and does not hold it.

    Red 2026-12-13: mutation removing `"client": "opencode"` from the stop payload; failed at
    `assert ... == ""`.
    """
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    config = _installed(tmp_path)
    session = tmp_path / "main"
    session.mkdir()
    make_repo(session, ".claude/\n")
    child = session / ".claude" / "worktrees" / "x"
    child.mkdir(parents=True)
    make_repo(child, ".claude/\n")
    run_start.start("FAST", root=child)
    event = {"event": "stop", "session_id": "ses_1", "cwd": str(session)}
    assert _gate(config, event).stdout.strip() == ""


def _edit_call(config, repo, tool, agent, args) -> subprocess.CompletedProcess:
    return _gate(config, {"event": "tool", "tool": tool, "agent": agent, "input": args,
                          "cwd": str(repo)})


def test_only_cca_fixer_edits_the_code_under_an_open_run(tmp_path, git_repo):
    """The opencode run of 2026-12-13: its orchestrator applied the fix with `patch` itself.

    Invariant: past L3, a `patch` or `write` of the code under audit by `cca-orchestrator` is
    refused; `cca-fixer`'s write is allowed; the orchestrator's patch of a file under
    `.claude/audits/` is allowed; a patch whose paths cannot be read is refused.
    Red 2026-12-13: mutation in `cca_opencode_gate.tool` passing `agent_type: "fixer"` for
    every edit; failed at the first `assert ... == 2`. Mutation in `_judge_edit` finding the run
    from the parent of a directory target (`find_root(target.parent.resolve())`); failed at the
    last `assert ... == 2` (the garbled patch).
    """
    from test_fixer_guard import _through_l3
    config = _installed(tmp_path)
    _through_l3(git_repo)
    patch = "*** Begin Patch\n*** Update File: stats.py\n@@\n-a\n+b\n*** End Patch"
    refused = _edit_call(config, git_repo, "patch", "cca-orchestrator", {"patchText": patch})
    assert refused.returncode == 2 and "only the fixer agent edits" in refused.stderr
    assert _edit_call(config, git_repo, "write", "cca-orchestrator",
                      {"path": "stats.py", "content": "x"}).returncode == 2
    assert _edit_call(config, git_repo, "write", "cca-fixer",
                      {"path": "stats.py", "content": "x"}).returncode == 0
    own = "*** Begin Patch\n*** Add File: .claude/audits/out/L4.json\n+[]\n*** End Patch"
    assert _edit_call(config, git_repo, "patch", "cca-orchestrator",
                      {"patchText": own}).returncode == 0
    assert _edit_call(config, git_repo, "patch", "cca-fixer",
                      {"patchText": "garbled"}).returncode == 0
    assert _edit_call(config, git_repo, "patch", "cca-orchestrator",
                      {"patchText": "garbled"}).returncode == 2


def test_every_file_of_a_patch_is_judged(tmp_path, git_repo):
    """Invariant: a patch that adds a run file and also updates the code is refused for the
    orchestrator, whichever file comes first.

    Red 2026-12-13: mutation of `_edited` returning only the first patch path
    (`findall(...)[:1]`); failed at `assert ... == 2`.
    """
    from test_fixer_guard import _through_l3
    config = _installed(tmp_path)
    _through_l3(git_repo)
    patch = ("*** Begin Patch\n*** Add File: .claude/audits/out/x.json\n+[]\n"
             "*** Update File: stats.py\n@@\n-a\n+b\n*** End Patch")
    assert _edit_call(config, git_repo, "patch", "cca-orchestrator",
                      {"patchText": patch}).returncode == 2
