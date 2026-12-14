#!/usr/bin/env python
"""opencode's CCA gate: run the Claude Code guards on what opencode's plugin hands over.

The plugin `cca-gate.ts` passes one JSON object on stdin:

  {"event": "tool", "tool": "shell" | "subagent" | "edit" | "write" | "patch",
   "agent": "...", "input": {...}, "cwd": "..."}
      Before one of those calls, made by the named agent. Exit 2 with the reason on stderr
      blocks the call; exit 0 lets it run.
  {"event": "stop", "session_id": "...", "cwd": "...", "stop_hook_active": bool}
      When a root session ends its turn. A reason printed on stdout is sent back into the
      session as a prompt, as a Claude Code Stop hook's block is; nothing printed lets it end.

The rules are not here. This script is installed beside `cca_pipeline_guard.py`,
`cca_stop_guard.py` and `cca_gate_core.py` and runs them with the payload Claude Code would
send, so both clients are held by one implementation.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

_HERE = pathlib.Path(__file__).resolve().parent
GUARD = _HERE / "cca_pipeline_guard.py"
STOP_GUARD = _HERE / "cca_stop_guard.py"
#: opencode runs the shell its configuration names (PowerShell on Windows by default), and
#: the plugin learns which only after a call is allowed, so a command is read both ways and
#: refused if either reading finds a refused commit.
_SHELL_TOOLS = ("Bash", "PowerShell")
#: The file lines of opencode's `patch` tool: `*** Add File: p`, `*** Update File: p`,
#: `*** Delete File: p` and `*** Move to: p`.
_PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", re.MULTILINE)


def _edited(name: str, args: dict, cwd) -> list[str]:
    """The paths an edit, write or patch call writes. A patch whose paths cannot be read is
    judged as an edit of `cwd`, so it is refused wherever any edit would be."""
    if name == "patch":
        return _PATCH_FILE.findall(str(args.get("patchText") or "")) or [str(cwd or ".")]
    path = args.get("path") or args.get("filePath")
    return [str(path)] if path else [str(cwd or ".")]


def _run(script: pathlib.Path, payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script)], input=json.dumps(payload),
                          capture_output=True, text=True, encoding="utf-8")


def tool(event: dict) -> int:
    name = event.get("tool")
    args = event.get("input")
    if not isinstance(args, dict):
        args = {}
    cwd = event.get("cwd")
    if name == "shell":
        payloads = [{"tool_name": shell, "tool_input": {"command": str(args.get("command") or "")},
                     "cwd": cwd} for shell in _SHELL_TOOLS]
    elif name == "subagent":
        # The agents are installed as `cca-<role>`; the guard knows the roles by name.
        role = str(args.get("agent") or "").removeprefix("cca-")
        prompt = str(args.get("prompt") or "")
        payloads = [{"tool_name": "Agent", "cwd": cwd,
                     "tool_input": {"subagent_type": role, "prompt": prompt}}]
    elif name in ("edit", "write", "patch"):
        # The calling agent stands where Claude Code's `agent_type` does: only `cca-fixer`
        # may edit the code under an open run.
        agent = str(event.get("agent") or "").removeprefix("cca-")
        payloads = [{"tool_name": "Edit", "cwd": cwd, "agent_type": agent,
                     "tool_input": {"file_path": path}} for path in _edited(name, args, cwd)]
    else:
        return 0
    for payload in payloads:
        result = _run(GUARD, payload)
        if result.returncode == 2:
            sys.stderr.write(result.stderr)
            return 2
    return 0


def stop(event: dict) -> int:
    payload = {"hook_event_name": "Stop", "cwd": event.get("cwd"),
               "session_id": event.get("session_id"),
               "stop_hook_active": bool(event.get("stop_hook_active")), "client": "opencode"}
    result = _run(STOP_GUARD, payload)
    try:
        decision = json.loads(result.stdout) if result.stdout.strip() else {}
    except ValueError:
        decision = {}
    if isinstance(decision, dict) and decision.get("decision") == "block":
        print(decision.get("reason", ""))
    return 0


def main() -> int:
    event = json.loads(sys.stdin.read() or "{}")
    if not isinstance(event, dict):
        return 0
    if event.get("event") == "tool":
        return tool(event)
    if event.get("event") == "stop":
        return stop(event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
