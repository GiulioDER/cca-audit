"""A Skill call starts /audit-fix only with the arguments the prompt's command line gave it.

Measured 2026-12-09: three sessions were each given `/audit-fix hunt src/mutmut/reachability.py
no-fix bugs`. Two called the skill with those arguments and opened `bugs` runs; the third called it
with `hunt src/mutmut/reachability.py no-fix`, so `pipeline start` had no `--profile bugs` to pass
and run 20261208T231941Z recorded `"profile": "full"` and dispatched the doc and perf auditors. The
skill reads only the arguments it is given, so the check sits at the Skill call, against the
prompt in the transcript.

The guard is driven through its real entry point with a Claude Code `Skill` payload, over
transcripts shaped as the three sessions' were: the task as the session's first prompt, and the
task as a message from another session (`isMeta`, tool results in the same turn).
"""

from __future__ import annotations

import importlib.util
import io
import json
import pathlib

import pytest

from cca_checks import plugin

_GUARD_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "cca_checks" / "plugin" / "hooks" / "cca_pipeline_guard.py"
)
_spec = importlib.util.spec_from_file_location("cca_pipeline_guard_skill", _GUARD_PATH)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

TASK = "/audit-fix hunt src/pkg/reach.py no-fix bugs"
BRIEF = (
    "Background (from the session that started this one):\n"
    "Hunt `src/pkg/reach.py` for pre-existing bugs in no-fix mode.\n\n"
    f"Task:\n{TASK}\n\nShared notes folder: C:\\notes\n"
)
PEER = (
    "Another Claude session sent a message:\n<cross-session-message from=\"local_1\">\n"
    f"Full task: run `{TASK}` in F:\\Work\\copy.\n\nHunt it, bugs profile.\n"
    "</cross-session-message>"
)


def _entry(content, prompt="p1", **extra) -> dict:
    return {"type": "user", "promptId": prompt, "message": {"role": "user", "content": content},
            **extra}


def _result(prompt="p1") -> dict:
    return _entry([{"type": "tool_result", "tool_use_id": "t", "content": "ok"}], prompt)


def _transcript(tmp_path, *entries) -> pathlib.Path:
    path = tmp_path / "session.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def _call(monkeypatch, transcript, args, skill="audit-fix", cwd=".") -> int:
    payload = json.dumps({"tool_name": "Skill", "cwd": str(cwd),
                          "transcript_path": str(transcript),
                          "tool_input": {"skill": skill, "args": args}})
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    return guard.main([])


def test_a_call_that_drops_the_profile_is_refused(monkeypatch, capsys, tmp_path):
    """Invariant: the arguments of the prompt's `/audit-fix` line reach the skill whole; the
    case is run 20261208T231941Z, whose call dropped `bugs`.

    Red 2026-12-09: mutation deleting the `read_skill` dispatch from `cca_pipeline_guard.main`
    (the code before this change has no Skill check, so the payload falls through to the shell
    path and is allowed); failed at `assert code == 2` (0 == 2).
    """
    transcript = _transcript(tmp_path, _entry(BRIEF))
    code = _call(monkeypatch, transcript, "hunt src/pkg/reach.py no-fix")
    assert code == 2
    assert "hunt src/pkg/reach.py no-fix bugs" in capsys.readouterr().err


def test_a_peer_message_with_the_command_is_judged_too(monkeypatch, tmp_path):
    """Invariant: a task sent by another session (an `isMeta` entry, followed by tool results
    of the same turn) is the prompt the call is checked against.

    Red 2026-12-09: mutation making `cca_gate_core.prompt_texts` drop `isMeta` entries; failed
    at `assert dropped == 2` (0 == 2).
    """
    transcript = _transcript(
        tmp_path, _entry("an older turn", "p0"),
        _entry(PEER, "p1", isMeta=True, origin={"kind": "peer"}), _result("p1"))
    dropped = _call(monkeypatch, transcript, "hunt src/pkg/reach.py no-fix")
    assert dropped == 2
    assert _call(monkeypatch, transcript, "hunt src/pkg/reach.py no-fix bugs") == 0


def test_the_relayed_arguments_are_allowed_in_any_order_and_spelling(monkeypatch, tmp_path):
    """Invariant: the check compares arguments, not text, so a faithful relay passes.

    Red 2026-12-09: mutation making `cca_gate_core.skill_reasons` compare `args` to the
    command as raw text; failed at `assert ... == 0` (2 == 0) for the reordered call.
    """
    transcript = _transcript(tmp_path, _entry(BRIEF))
    assert _call(monkeypatch, transcript, "bugs no-fix hunt ./src\\pkg\\reach.py") == 0


@pytest.mark.parametrize("entries", [
    [_entry("please audit my change")],
    [_entry(BRIEF, "p0"), _result("p0"), _entry("now run the deferred pass", "p1")],
])
def test_a_prompt_without_the_command_is_not_judged(monkeypatch, tmp_path, entries):
    """Control: a prompt that writes no `/audit-fix` line, including a later turn after one
    that did, leaves the call alone. Nonbehavioural for red proof: it guards against a
    refusal, and every mutation above leaves it green."""
    transcript = _transcript(tmp_path, *entries)
    assert _call(monkeypatch, transcript, "deferred") == 0


def test_the_skill_body_is_not_read_as_the_prompt(monkeypatch, tmp_path):
    """Invariant: the skill body the Skill tool injects (`sourceToolUseID`) is not the prompt,
    though it is full of `/audit-fix` examples, so an example cannot vouch for a call.

    Red 2026-12-09: mutation removing the `sourceToolUseID` filter from
    `cca_gate_core.prompt_texts`; failed at `assert ... == 2` (0 == 2).
    """
    body = _entry([{"type": "text", "text": "Run `/audit-fix files a.py` or `/audit-fix deep`."}],
                  "p1", isMeta=True, sourceToolUseID="t")
    transcript = _transcript(tmp_path, _entry(BRIEF), _result(), body)
    assert _call(monkeypatch, transcript, "deep") == 2
    assert _call(monkeypatch, transcript, "hunt src/pkg/reach.py no-fix bugs") == 0


def test_a_typed_command_is_compared_by_its_args_tag(monkeypatch, tmp_path):
    """Invariant: a command typed in the client arrives as tags, and its `<command-args>` are
    what the call must carry.

    Red 2026-12-09: mutation removing the `_SLASH_COMMAND` branch from
    `cca_gate_core.audit_commands`; failed at `assert ... == 2` (0 == 2).
    """
    typed = ("<command-message>audit-fix</command-message>\n<command-name>/audit-fix"
             "</command-name>\n<command-args>hunt src/pkg/reach.py bugs</command-args>")
    transcript = _transcript(tmp_path, _entry(typed))
    assert _call(monkeypatch, transcript, "hunt src/pkg/reach.py") == 2
    assert _call(monkeypatch, transcript, "hunt src/pkg/reach.py bugs") == 0


def test_prose_after_the_command_is_not_an_argument(monkeypatch, tmp_path):
    """Invariant: the command line stops at the first word that is no argument, so prose
    after it (`for bugs`) is not demanded.

    Red 2026-12-09: mutation removing the `break` on a non-argument word in
    `cca_gate_core.audit_commands`; failed at `assert ... == 0` (2 == 0).
    """
    transcript = _transcript(tmp_path, _entry("/audit-fix hunt src/pkg/reach.py to look for bugs"))
    assert _call(monkeypatch, transcript, "hunt src/pkg/reach.py") == 0


def test_another_skill_and_an_unreadable_transcript_are_allowed(monkeypatch, tmp_path):
    """Control: the check judges only the audit-fix skills, and with no transcript it has
    nothing to compare. Nonbehavioural for red proof: it guards against a refusal."""
    transcript = _transcript(tmp_path, _entry(BRIEF))
    assert _call(monkeypatch, transcript, "x", skill="auditor-memory") == 0
    assert _call(monkeypatch, tmp_path / "missing.jsonl", "hunt") == 0


def test_hook_snippet_routes_skill_calls_through_the_guard(tmp_path):
    """Invariant: the installer's settings snippet wires the `Skill` tool to the guard.

    Red 2026-12-09: mutation deleting the `"matcher": "Skill"` entry from
    `installer.hook_snippet`; failed at `assert skill` ([] is falsy).
    """
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]
    skill = [e for e in snippet["PreToolUse"] if e.get("matcher") == "Skill"]
    assert skill
    assert "cca_pipeline_guard.py" in skill[0]["hooks"][0]["command"]


@pytest.mark.parametrize("asked, called", [
    ("hunt src/pkg/reach.py no-pr", "hunt src/pkg/reach.py"),
    ("continue", ""),
])
def test_continue_and_no_pr_are_arguments(monkeypatch, tmp_path, asked, called):
    """Red 2026-12-25: with each word in turn taken out of `AUDIT_KEYWORDS`, its call was allowed
    (0 == 2).
    """
    transcript = _transcript(tmp_path, _entry(f"Task:\n/audit-fix {asked}\n"))
    assert _call(monkeypatch, transcript, called) == 2
    assert _call(monkeypatch, transcript, asked) == 0
