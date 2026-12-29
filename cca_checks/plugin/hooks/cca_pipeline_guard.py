#!/usr/bin/env python
"""PreToolUse hook: refuse a commit while a CCA run has unsatisfied gates.

This is the enforcement half of `cca_checks/pipeline_state.py`. The pipeline's
layers used to be enforced by prose alone, which meant an orchestrator could skip
L2.5 (anti-hallucination) or L6 (architect gate) and produce a commit that looked
exactly like a verified one. This hook makes that particular commit impossible
rather than merely discouraged.

WHY IT IMPORTS NOTHING FROM `cca_checks`. It runs from the user's global hooks
directory, against every repository they touch, including ones where
`cca_checks` was never installed. An `ImportError` in a PreToolUse hook is not a
safe failure: it either blocks every commit on the machine or, worse, is
swallowed and silently stops guarding. The rules live in `cca_gate_core.py`,
installed beside this file and loaded BY PATH, so they exist once and use only
the stdlib. If that file is missing while a run is open, the guard refuses
rather than guessing, because failing open there would ship unverified fixes.

WHAT IS IN WHICH FILE. This file reads the payload, finds the runs a commit must satisfy,
judges and refuses. Reading the command is in the `cca_guard_*.py` files beside it, which
`cca_guard_words.py` lists; they are loaded by path for the same reason. When one is missing
or cannot be loaded and a run is open, the guard refuses every command it cannot show to be
harmless without them (`_may_commit`).

BEHAVIOUR
  no state file            -> exit 0 (no audit in flight; this hook has no opinion)
  command is not a commit  -> exit 0
  state file unparseable   -> exit 2 (a run started; assuming it finished is the
                              optimistic guess the gate exists to remove)
  gates unsatisfied        -> exit 2, with the missing layers named on stderr
  gates satisfied          -> exit 0

AGENT LAUNCHES. Wired to the `Agent` matcher too, it refuses an L1 auditor launched
before Step 1 built the brief, or with a prompt that does not carry it
(`cca_gate_core.dispatch_reasons`). Every other launch, and every launch outside an
open DIFF or HUNT run, is allowed.

EDITS. Wired to the `Edit|Write|MultiEdit|NotebookEdit` matcher, it refuses an edit of the
code under an open run unless the fixer agent makes it, after L3 (`cca_gate_core.edit_reasons`).
The run's own files under `.claude/audits/` are never refused.

SKILL CALLS. Wired to the `Skill` matcher, it refuses a call that starts `/audit-fix` with
other arguments than the `/audit-fix` line of the prompt that started the turn
(`cca_gate_core.skill_reasons`), whether or not a run is open.

Exit 2 is the Claude Code convention for "block this tool call and show stderr to
the model", so the refusal arrives as a correction rather than as a crash.

WHICH COMMAND IS A COMMIT, AND WHERE IT RUNS. The command is parsed the way the shell
that runs it would parse it (bash for the `Bash` tool, PowerShell for the `PowerShell`
tool), and one walk over the parse answers both questions (`commit_directories`): is
there a `git commit` that would run, and in which directory. The walk starts from the
payload's `cwd` (else this process's) and follows `cd`, `pushd`, `popd`, `env -C`,
`git -C`, subshells, `bash -c`, `eval` and the and-or lists that decide whether a `cd`
ran, keeping every directory the shell could be in. A directory it cannot know (a
variable it cannot see, `cd -` before any `cd`) is judged against every open run.

From each directory the run is the nearest one walking up to the repository root
(`find_root`), plus any registered run elsewhere inside that same repository
(`_commit_roots`), because a commit ships the whole index of its repository. A run in
any other checkout, including one that merely contains this one (the main checkout
above `.claude/worktrees/<x>`) or one nested inside it, stays out of scope.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import re
import sys
import threading

_HERE = pathlib.Path(__file__).resolve().parent


def _load_core():
    path = _HERE / "cca_gate_core.py"
    spec = importlib.util.spec_from_file_location("cca_gate_core", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_part(name: str):
    """The guard's file `name` from beside this one, loaded once per directory."""
    key = str(_HERE / name)
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, _HERE / f"{name}.py")
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[key] = module
    return sys.modules[key]


#: Why the parts that read a command could not be loaded, or None. `_decide` refuses on it.
_PARTS_ERROR: Exception | None = None
try:
    _walk = _load_part("cca_guard_walk")
    _Maybe = _walk._Maybe
    commit_directories = _walk.commit_directories
    chained_with = _load_part("cca_guard_bash").chained_with
    ps_chained_with = _load_part("cca_guard_powershell").ps_chained_with
except Exception as exc:  # noqa: BLE001 (raising here would exit 1, which blocks nothing)
    _PARTS_ERROR = exc


def find_root(start: pathlib.Path) -> pathlib.Path | None:
    """Nearest ancestor holding a CCA run state, bounded by the repo root."""
    for candidate in [start, *start.parents]:
        if (candidate / ".claude" / "audits" / "run-state.json").exists():
            return candidate
        if (candidate / ".git").exists():
            # Reached the checkout root without finding a run. Do not keep
            # walking into the parent of the repository: a run open in a sibling
            # checkout must never block a commit in this one.
            return None
    return None


def _checkout_top(start: pathlib.Path) -> pathlib.Path | None:
    """The nearest ancestor (or `start`) that is a checkout root, i.e. holds `.git`."""
    for candidate in [start, *start.parents]:
        if (candidate / ".git").exists():
            return candidate
    return None


def _registered_roots() -> list[pathlib.Path]:
    """The open run registry; a lookup aid, so any failure to read it is no entries."""
    try:
        return _load_core().registered_roots()
    except Exception:  # noqa: BLE001 (the registry never decides a verdict on its own)
        return []


def _same_path(a: pathlib.Path, b: pathlib.Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _inside(path: pathlib.Path, top: pathlib.Path) -> bool:
    return _same_path(path, top) or any(_same_path(p, top) for p in path.parents)


def _commit_roots(directory, base: pathlib.Path) -> list[pathlib.Path]:
    """Every run root a commit made in `directory` (a path, a `_Maybe` or None) must satisfy.

    The walk up from the directory finds a run at or above it. A run opened in a
    subdirectory of the same repository is below it, so the registry supplies that one:
    a registered root counts when its nearest checkout is the commit's checkout, which
    leaves out runs in nested checkouts and in sibling worktrees.

    `None` is a commit whose directory the command does not let us know (`git -C "$X"`,
    `cd "$(...)"`), so every open run is judged. A `_Maybe` is text that may run a commit
    the walk cannot see (`trap`, `eval "$X"`, a malformed line naming one); it is judged
    against the run of the checkout it starts in and every registered run inside that
    checkout, nested worktrees included, because judging every run on the machine for
    every command that merely names git and commit would refuse most of them. Its start
    is the directory the walk had reached there, not the session's: `cd <other repo> &&
    python - <<EOF` runs its text in the other repository. A start the walk cannot know
    is judged like `None`. A directory
    whose files cannot be read (`exists()` raises on POSIX for EACCES) is judged as
    unknown, since an exception here would exit 1, which Claude Code does not treat as a
    refusal.
    """
    try:
        if isinstance(directory, _Maybe) and directory.start is not None:
            start = directory.start.resolve()
            top = _checkout_top(start) or start
            roots = [find_root(start), *(r for r in _registered_roots() if _inside(r, top))]
        elif directory is None or isinstance(directory, _Maybe):
            roots = [find_root(base.resolve()), *_registered_roots()]
        else:
            start = directory.resolve()
            roots = [find_root(start)]
            top = _checkout_top(start)
            if top is not None:
                for root in _registered_roots():
                    owner = _checkout_top(root) if _inside(root, top) else None
                    if owner is not None and _same_path(owner, top):
                        roots.append(root)
    except (OSError, ValueError, RuntimeError):
        if directory is None or isinstance(directory, _Maybe):
            return [base]  # judged as the session's own checkout; reading it is _judge's job
        return _commit_roots(None, base)
    unique: list[pathlib.Path] = []
    for root in roots:
        if root is not None and not any(_same_path(root, seen) for seen in unique):
            unique.append(root)
    return unique


def read_command(raw: str) -> str:
    """Extract the shell command from a hook payload.

    Accepts both the JSON envelope Claude Code sends and a bare command piped in
    by a `case` wrapper, because this repository's other hooks are invoked both
    ways and a guard that silently sees an empty command guards nothing.
    """
    text = raw.strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(payload, dict):
            tool_input = payload.get("tool_input")
            if isinstance(tool_input, dict):
                return str(tool_input.get("command", "") or "")
            return str(payload.get("command", "") or "")
    return text


def read_dialect(raw: str) -> str:
    """`ps` for the PowerShell tool's payload, else `bash` (also for a bare command)."""
    text = raw.strip()
    if not text.startswith("{"):
        return "bash"
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return "bash"
    return "ps" if isinstance(payload, dict) and payload.get("tool_name") == "PowerShell" \
        else "bash"


#: A commit that names another index or repository ships something the staged check
#: never read (it reads the default index of this checkout).
_REDIRECTED_GIT = re.compile(
    r"\bGIT_(?:INDEX_FILE|DIR|WORK_TREE|OBJECT_DIRECTORY|COMMON_DIR)\s*=|--(?:git-dir|work-tree)\b"
)


def read_cwd(raw: str) -> str | None:
    """The payload's `cwd`, when the JSON envelope carries one."""
    text = raw.strip()
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    return cwd if isinstance(cwd, str) and cwd else None


def refuse(root: pathlib.Path, reasons: list[str]) -> int:
    print("CCA pipeline gate: this commit is blocked.\n", file=sys.stderr)
    for reason in reasons:
        print(f"  - {reason}", file=sys.stderr)
    print(
        "\nThe CCA audit+fix pipeline is open in this checkout and has not finished."
        "\nRun each layer named above, re-reading its section of audit-fix.md; the"
        "\nrecord command for each layer is in the Contract table at its top (L2.6 and"
        "\nL5.6 are recorded by their tools). A paused run must be resumed first, and a"
        "\nno-fix run never commits. The commit proceeds once nothing is listed here."
        "\n"
        "\nIf this commit is unrelated to the audit, close the run explicitly:"
        f"\n  python -m cca_checks pipeline abort --reason \"<why>\"   (in {root})"
        "\nAborting is recorded in .claude/audits/EXECUTION_LOG.md. Deleting the"
        "\nstate file by hand is not an alternative: it leaves no trail, which is"
        "\nthe exact failure this gate replaces.",
        file=sys.stderr,
    )
    return 2


#: Seconds the guard may take to decide before it stops and fails closed. A hook past its
#: 60 s timeout lets the command through wherever the time went (the parser, the walk, the
#: file system), so the clock bounds the whole decision; the bounds inside the walk only
#: make the common slow cases fast. The fingerprint inside `_judge` stops itself at 30 s.
_WATCHDOG_S = 45.0


def _watchdog(base: pathlib.Path) -> threading.Timer:
    """A timer that ends the process with a decision if the guard has not decided in time.

    It refuses when a run could be open (at the session's checkout or in the registry),
    and allows otherwise: with no run to judge the guard has no opinion.
    """
    def expire() -> None:
        try:
            open_run = find_root(base.resolve()) is not None or bool(_registered_roots())
        except Exception:  # noqa: BLE001 (cannot tell: a run may be open)
            open_run = True
        if open_run:
            print("CCA pipeline gate: the guard could not judge this command in time, and a "
                  "CCA run is open, so the command is refused. Run `git commit` as a plain "
                  "command, apart from the rest.", file=sys.stderr)
        sys.stderr.flush()
        os._exit(2 if open_run else 0)

    timer = threading.Timer(_WATCHDOG_S, expire)
    timer.daemon = True
    timer.start()
    return timer


def main(argv: list[str] | None = None) -> int:
    try:
        raw = sys.stdin.read()
    except (OSError, UnicodeDecodeError):
        # No readable stdin means no command to judge. Allowing is correct: the
        # guard only ever constrains a commit it can actually see.
        return 0

    skill = read_skill(raw)
    if skill is not None:
        return _judge_skill(*skill)

    agent = read_agent(raw)
    if agent is not None:
        return _judge_dispatch(pathlib.Path(read_cwd(raw) or os.getcwd()), *agent)

    edit = read_edit(raw)
    if edit is not None:
        return _judge_edit(pathlib.Path(read_cwd(raw) or os.getcwd()), *edit)

    command = read_command(raw)
    if not command:
        return 0

    base = pathlib.Path(read_cwd(raw) or os.getcwd())
    timer = _watchdog(base)
    try:
        return _decide(command, base, read_dialect(raw))
    finally:
        timer.cancel()


#: Characters that spell a word as itself once quotes and backslashes are dropped: no
#: expansion, substitution or group.
_PLAIN = re.compile(r"[\w\s.,:;=+@~/&|<>'\"\\-]*", re.ASCII)
#: `pwsh` and `powershell` take a script in base64, and `iex` runs text from a pipe: both hide
#: what they name.
_NAMED = re.compile(r"git|commit|pwsh|powershell|iex|invoke-expression")


def _may_commit(command: str) -> bool:
    """Whether `command` could run a commit, judged without the parts that parse it.

    Wider than the walk on purpose: it is wrong only towards refusing, and still lets a
    reinstall or `pipeline abort` through.
    """
    bare = re.sub(r"['\"\\]", "", command.replace("\\\n", "")).lower()
    return _PLAIN.fullmatch(command) is None or _NAMED.search(bare) is not None


def _named_directories(command: str, base: pathlib.Path) -> list[pathlib.Path]:
    """The directories that words of `command` name, whatever each word is for."""
    found = []
    for word in set(re.split(r"[\s'\"=;&|<>]+", command)):
        if os.name == "nt":
            word = re.sub(r"^/([A-Za-z])/", r"\1:/", word)  # Git Bash writes C:/ as /c/
        path = os.path.join(base, os.path.expanduser(word))
        if os.path.isdir(path):
            found.append(pathlib.Path(path).resolve())
    return found


def _decide_unread(command: str, base: pathlib.Path) -> int:
    """`_decide` when the command cannot be parsed: 2 when it may commit and a run is open."""
    if not _may_commit(command):
        return 0
    try:
        named = _named_directories(command, base)
        roots = [*map(find_root, [base.resolve(), *named]), *_registered_roots()]
    except (OSError, ValueError, RuntimeError):
        roots = [base]
    for root in roots:
        if root is not None:
            return refuse(root, [
                f"a cca_guard_*.py file could not be loaded next to this guard ({_PARTS_ERROR}), "
                "so it cannot read this command; reinstall with `cca-audit install --target .`"
            ])
    return 0


def _decide(command: str, base: pathlib.Path, dialect: str) -> int:
    """Exit code for a shell command: 2 when a commit in it is refused, else 0."""
    if _PARTS_ERROR is not None:
        return _decide_unread(command, base)
    directories = commit_directories(command, base, dialect)
    roots: list[pathlib.Path] = []
    unknown_roots: set[str] = set()
    for directory in directories:
        for root in _commit_roots(directory, base):
            if directory is None or isinstance(directory, _Maybe):
                unknown_roots.add(os.path.normcase(str(root)))
            if not any(_same_path(root, seen) for seen in roots):
                roots.append(root)
    for root in roots:
        refused = _judge(root, command, dialect)
        if refused:
            if os.path.normcase(str(root)) in unknown_roots:
                print("\n(The guard could not tell from the command where a commit in it runs,"
                      "\nor whether it commits at all: it names git and commit, or runs text"
                      "\nthe guard cannot read. Every open run it could affect was judged."
                      "\nRun `git commit` as a plain command with the directory named"
                      "\nliterally.)", file=sys.stderr)
            return refused
    return 0


def read_agent(raw: str) -> tuple[str, str] | None:
    """(subagent_type, prompt) when the payload is an Agent launch, else None."""
    text = raw.strip()
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("tool_name") != "Agent":
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    prompt = tool_input.get("prompt")
    return str(tool_input.get("subagent_type") or ""), prompt if isinstance(prompt, str) else ""


def _judge_dispatch(base: pathlib.Path, agent_type: str, prompt: str) -> int:
    """Exit code for an Agent launch: 2 when it is an L1 auditor launched without the brief.

    An unreadable state or a core that will not load allows the launch: the commit gate
    refuses both at the end of the run, and an auditor is cheaper to repeat than a session
    that cannot launch any agent at all.
    """
    try:
        root = find_root(base.resolve())
        if root is None:
            return 0
        core = _load_core()
        state = core.read_state(root)
        if state is None:
            return 0
        reasons = core.dispatch_reasons(root, state, agent_type, prompt)
    except Exception:  # noqa: BLE001 (fail open, see the docstring)
        return 0
    if not reasons:
        return 0
    print(f"CCA pipeline gate: this {agent_type} launch is blocked.\n", file=sys.stderr)
    for reason in reasons:
        print(f"  - {reason}", file=sys.stderr)
    print("\nStep 1 of audit-fix.md: every L1 auditor prompt carries the prior-bugs brief.",
          file=sys.stderr)
    return 2


#: The tools that write a file, and the input field naming it.
_EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
               "NotebookEdit": "notebook_path"}


def read_edit(raw: str) -> tuple[str, str] | None:
    """(path, agent_type) when the payload is an edit tool's call, else None.

    `agent_type` is "" for the session's own call: Claude Code (2.1.337, measured
    2026-12-13) sends the key only for a call made inside a subagent.
    """
    text = raw.strip()
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("tool_name") not in _EDIT_TOOLS:
        return None
    tool_input = payload.get("tool_input")
    path = tool_input.get(_EDIT_TOOLS[payload["tool_name"]]) if isinstance(tool_input, dict) \
        else None
    if not isinstance(path, str) or not path:
        return None
    return path, str(payload.get("agent_type") or "")


def _judge_edit(base: pathlib.Path, path: str, agent_type: str) -> int:
    """Exit code for an edit: 2 when it writes the code under an open run by any but the fixer.

    The run is the one holding the edited file (`find_root` from its directory). A state that
    cannot be read, or a core that will not load, refuses, as the commit guard does: the edit
    would land unjudged in a run that cannot be shown to allow it.
    """
    target = pathlib.Path(path) if os.path.isabs(path) else base / path
    root = find_root((target if target.is_dir() else target.parent).resolve())
    if root is None:
        return 0
    try:
        core = _load_core()
        state = core.read_state(root)
        if state is None:
            return 0
        reasons = core.edit_reasons(root, state, agent_type, target)
    except Exception as exc:  # noqa: BLE001 (a run is open: refuse rather than guess)
        reasons = [f"the CCA gate could not evaluate this run ({exc.__class__.__name__}: {exc})"]
    if not reasons:
        return 0
    print(f"CCA pipeline gate: this edit of {path} is blocked.\n", file=sys.stderr)
    for reason in reasons:
        print(f"  - {reason}", file=sys.stderr)
    print(f"\nThe CCA run in {root} is open. If the edit is unrelated to it, retire the run: "
          f"python -m cca_checks pipeline abort --root \"{root}\" --reason \"<why>\"",
          file=sys.stderr)
    return 2


def read_skill(raw: str) -> tuple[str, str, str, str] | None:
    """(skill, args, transcript_path, cwd) when the payload is a Skill call, else None."""
    text = raw.strip()
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("tool_name") != "Skill":
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    return (str(tool_input.get("skill") or ""), str(tool_input.get("args") or ""),
            str(payload.get("transcript_path") or ""), str(payload.get("cwd") or ""))


def _judge_skill(skill: str, args: str, transcript: str, cwd: str) -> int:
    """Exit code for a Skill call: 2 when it starts /audit-fix with other arguments than asked.

    A transcript that cannot be read, or a core that will not load, allows the call: this
    check compares two texts, and without one of them it has nothing to compare.
    """
    try:
        reasons = _load_core().skill_reasons(skill, args, transcript, cwd)
    except Exception:  # noqa: BLE001 (fail open, see the docstring)
        return 0
    if not reasons:
        return 0
    print(f"CCA pipeline gate: this {skill} call is blocked.\n", file=sys.stderr)
    for reason in reasons:
        print(f"  - {reason}", file=sys.stderr)
    return 2


def _judge(root: pathlib.Path, command: str, dialect: str = "bash") -> int:
    """Exit code for a commit against the run open at `root`: 0, or 2 with the reasons."""
    try:
        core = _load_core()
    except Exception as exc:  # noqa: BLE001 (a core that cannot load refuses)
        # A run is open, so failing open here would ship unverified fixes. Any
        # exception, not only ImportError: a core that raises RuntimeError at import
        # would otherwise exit 1, which Claude Code treats as non blocking.
        return refuse(root, [
            f"cca_gate_core.py could not be loaded next to this guard ({exc}); reinstall "
            "with `cca-audit install --target .`"
        ])
    try:
        try:
            state = core.read_state(root)
        except ValueError as exc:
            return refuse(
                root, [f"{exc}; a run was started and cannot be shown to have finished"]
            )
        if state is None:
            return 0
        legacy = core.is_legacy(state)
        if not legacy and _REDIRECTED_GIT.search(command):
            return refuse(root, [
                "this commit names another git index or repository (GIT_INDEX_FILE, "
                "GIT_DIR, --git-dir or similar); the gate judges this checkout's own index, "
                "so it cannot vouch for what such a commit ships. Commit without it"
            ])
        chained = ps_chained_with if dialect == "ps" else chained_with
        separator = None if legacy else chained(command)
        if separator:
            return refuse(root, [
                f"this commit is chained with other commands (`{separator}`); the gate "
                "judges the tree before the command runs, so an edit in the same command "
                "would be committed unjudged. Run the edits, `git add` and `git commit` "
                "as separate commands"
            ])
        # One deadline for the fingerprint and the staged check: two would let the guard
        # outrun its hook timeout, and a hook that times out lets the commit through.
        tree, staged_ok = (None, True) if legacy else core.commit_view(root)
        reasons = core.commit_reasons(state, tree)
        if not reasons and staged_ok is not True:
            reasons = [
                "a staged file differs from its working tree content (or the two could "
                "not be compared), so this commit would ship content no verdict judged; "
                "re-stage it (`git add <file>`) or restore it, then commit"
            ]
    except Exception as exc:  # noqa: BLE001 (a run that cannot be judged refuses)
        # An uncaught exception exits 1, which Claude Code treats as non blocking, so a
        # run that cannot be evaluated would let the commit through. Refuse instead.
        return refuse(root, [
            f"the CCA gate could not evaluate this run ({exc.__class__.__name__}: {exc}); "
            "a run was started and cannot be shown to have finished"
        ])
    if reasons:
        return refuse(root, reasons)
    return 0


if __name__ == "__main__":
    sys.exit(main())
