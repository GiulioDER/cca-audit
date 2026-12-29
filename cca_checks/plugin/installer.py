"""The installers for Claude Code (`install`), Codex (`install_codex`) and opencode
(`install_opencode`).

Reads the packaged agents, commands, tools and hooks through `importlib.resources`
and writes them into a target's `.claude/` or a Codex skills root. The package
`__init__` re-exports the public names; private helpers live here, so a test that
patches one (`installer._write`) patches this module, not the package.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from importlib import resources

#: The package whose data files hold the resources. Named, not `__name__`: this is a
#: module, and on Python 3.10 and 3.11 `resources.files` refuses a non-package name.
_PACKAGE = "cca_checks.plugin"


# Our own files are named `cca-*.md`; the orchestrator commands `audit-fix*.md`
# (canonical plus the DEEP alias). Globs, not hardcoded lists: an auditor added
# tomorrow ships without anyone remembering to update a manifest here.
_AGENT_GLOB = "cca-*.md"
_COMMAND_GLOB = "audit-fix*.md"
# The two checkers the orchestrator shells out to BY PATH (Step 2.6 scorecard,
# Step 5.6 red-state proof). `test_*` is excluded: their tests run in this
# repo's CI and have no business in a user's .claude/.
_TOOL_GLOB = "cca_*.py"
# PreToolUse guards. Unlike tools/, these are not invoked by the orchestrator:
# the harness runs them, which is the entire point -- a gate the orchestrator
# has to remember to call is a gate it can forget to call.
_HOOK_GLOB = "cca_*.py"
_CODEX_SKILL_NAME = "cca-audit"
_REQUIRED_CODEX_AGENT_FILES = frozenset(
    {
        "cca-architect-reviewer.md",
        "cca-bug-auditor.md",
        "cca-code-auditor.md",
        "cca-dep-auditor.md",
        "cca-deploy-auditor.md",
        "cca-differential-review.md",
        "cca-doc-auditor.md",
        "cca-env-validator.md",
        "cca-fix-planner.md",
        "cca-fixer.md",
        "cca-fp-check.md",
        "cca-numeric-auditor.md",
        "cca-perf-auditor.md",
        "cca-security-auditor.md",
    }
)

# Agent names CCA-Audit dispatches. Our *files* are cca-*.md but their
# frontmatter `name:` is generic, so a project that already defines one of
# these has a collision no filename check can see -- one agent silently
# shadows the other.
_DISPATCHED_NAMES = re.compile(
    r"^name:[ \t]*("
    r"(?:code|bug|security|perf|doc|numeric|dep|deploy)-auditor"
    r"|env-validator|fp-check|fix-planner|fixer|differential-review|architect-reviewer"
    r")[ \t]*$",
    re.MULTILINE,
)


@dataclass
class InstallResult:
    """What an install actually did, so the CLI can report it instead of guessing."""

    installed: int = 0
    backed_up: int = 0
    warnings: list[str] = field(default_factory=list)


def _iter_resources(subdir: str, pattern: str):
    """Yield (filename, text) for packaged markdown matching `pattern`.

    Sorted so install output is deterministic; a run-to-run reordering makes
    diffing two install logs useless.
    """
    root = resources.files(_PACKAGE).joinpath(subdir)
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if entry.is_file() and pathlib.PurePath(entry.name).match(pattern):
            yield entry.name, entry.read_text(encoding="utf-8")


def iter_agents():
    """Yield (filename, text) for every packaged auditor agent."""
    return _iter_resources("agents", _AGENT_GLOB)


def iter_commands():
    """Yield (filename, text) for every packaged orchestrator command."""
    return _iter_resources("commands", _COMMAND_GLOB)


def iter_tools():
    """Yield (filename, text) for every packaged pipeline checker."""
    return (
        (name, text)
        for name, text in _iter_resources("tools", _TOOL_GLOB)
        if not name.startswith("test_")
    )


def iter_hooks():
    """Yield (filename, text) for every packaged harness guard."""
    return (
        (name, text)
        for name, text in _iter_resources("hooks", _HOOK_GLOB)
        if not name.startswith("test_")
    )


#: Every hook file the package ships. The commit guard is `cca_pipeline_guard.py` and its
#: `cca_guard_*.py` parts: without one of them it cannot read a command.
HOOK_FILES = (
    "cca_pipeline_guard.py", "cca_stop_guard.py", "cca_gate_core.py", "cca_guard_bash.py",
    "cca_guard_paths.py", "cca_guard_powershell.py", "cca_guard_programs.py",
    "cca_guard_shell.py", "cca_guard_walk.py", "cca_guard_words.py",
)

#: The installed files a run depends on, by `.claude/` subdirectory, with the packaged
#: iterator that holds the current copy of each.
_WATCHED = (
    ("commands", iter_commands, ("audit-fix.md",)),
    ("tools", iter_tools, ("cca_scorecard.py", "cca_tautology_check.py")),
    ("hooks", iter_hooks, HOOK_FILES),
)


def user_claude_dir() -> pathlib.Path:
    """The user level `.claude/` directory (`~/.claude`)."""
    return pathlib.Path.home() / ".claude"


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def stale_copies(root: str | pathlib.Path = ".",
                 user_dir: str | pathlib.Path | None = None) -> list[str]:
    """One warning per installed pipeline file that differs from this package's copy.

    Looks in `<root>/.claude/` and in the user level `.claude/` (`user_claude_dir()`
    unless `user_dir` is given). Bytes are compared after CRLF is normalised to LF, so
    a checkout's line endings are not a difference. A missing or unreadable file is
    not a warning: only a copy that exists and differs can mislead a run.

    WHY. A project's gitignored `.claude/` from an older install used to shadow the
    user level one, and audit-fix.md ran its months-old tools under new prose with
    nothing saying so. The tools now run from the package, but a stale command file or
    hook still runs, so `pipeline start` names each one and how to refresh it.
    """
    packaged: dict[str, bytes] = {}
    for subdir, iterator, names in _WATCHED:
        texts = dict(iterator())
        for name in names:
            if name in texts:
                packaged[f"{subdir}/{name}"] = _lf(texts[name].encode("utf-8"))
    claude_dirs = [pathlib.Path(root) / ".claude",
                   pathlib.Path(user_dir) if user_dir is not None else user_claude_dir()]
    warnings: list[str] = []
    seen: set[str] = set()
    for claude_dir in claude_dirs:
        key = os.path.normcase(os.path.realpath(claude_dir))
        if key in seen:
            continue
        seen.add(key)
        for relative, expected in packaged.items():
            path = claude_dir.joinpath(*relative.split("/"))
            try:
                if not path.is_file() or _lf(path.read_bytes()) == expected:
                    continue
            except OSError:
                continue
            warnings.append(
                f"{path} differs from the copy in the installed cca_checks package (left by "
                f"an older install?); refresh it with `cca-audit install --target "
                f"{claude_dir.parent}`"
            )
    return warnings


def _iter_tree(subdir: str):
    """Yield relative paths and text for every packaged file below `subdir`."""
    root = resources.files(_PACKAGE)
    for part in pathlib.PurePosixPath(subdir).parts:
        root = root.joinpath(part)

    def walk(directory, prefix: pathlib.PurePosixPath):
        for entry in sorted(directory.iterdir(), key=lambda item: item.name):
            relative = prefix / entry.name
            if entry.is_dir():
                yield from walk(entry, relative)
            elif entry.is_file():
                yield relative.as_posix(), entry.read_text(encoding="utf-8")

    return walk(root, pathlib.PurePosixPath())


def iter_guides():
    """Yield packaged operator workflow guides."""
    return _iter_resources("guides", "*.md")


def iter_codex_skill():
    """Yield the complete Codex skill, reusing canonical pipeline resources.

    The adapter itself is Codex specific. The pipeline, role prompts, and checker
    scripts are projected from their canonical package resources at install time,
    so the Claude and Codex surfaces cannot acquire independent audit contracts.
    """
    yield from _iter_tree(f"codex/{_CODEX_SKILL_NAME}")

    commands = dict(iter_commands())
    pipeline = commands.get("audit-fix.md")
    if pipeline is not None:
        yield "references/pipeline.md", pipeline
    for name, text in iter_guides():
        yield f"references/{name}", text
    for name, text in iter_agents():
        yield f"references/agents/{name}", text
    for name, text in iter_tools():
        yield f"scripts/{name}", text


def default_codex_skills_root() -> pathlib.Path:
    """Return the user skill root Codex auto-discovers."""
    configured = os.environ.get("CODEX_HOME")
    codex_home = pathlib.Path(configured) if configured else pathlib.Path.home() / ".codex"
    return codex_home / "skills"


#: opencode's permission action for each Claude Code tool an agent file may list. opencode has no
#: tool list, so an action whose tools the Claude Code agent lacks is denied.
_OPENCODE_ACTIONS = {
    "edit": ("Edit", "Write", "MultiEdit", "NotebookEdit"),
    "shell": ("Bash",),
    "subagent": ("Agent", "Task"),
    "webfetch": ("WebFetch",),
    "websearch": ("WebSearch",),
}


def opencode_agent(text: str) -> str:
    """A Claude Code agent file as an opencode subagent: its description and prompt, with every
    action denied that its `tools:` line does not grant.

    Code Mode (`execute`) is always denied: it calls other tools from inside one, and a model
    given it dispatched no agent at all in the 2026-12-13 spike.
    """
    _, header, body = text.split("---\n", 2)
    description = re.search(r"^description:[ \t]*(.*)$", header, re.MULTILINE)
    tools = re.search(r"^tools:[ \t]*(.*)$", header, re.MULTILINE)
    if description is None or tools is None:
        raise RuntimeError("an agent resource has no description or tools; reinstall cca-audit")
    granted = {tool.strip() for tool in tools.group(1).split(",")}
    actions = ["execute", *(action for action, names in _OPENCODE_ACTIONS.items()
                            if granted.isdisjoint(names))]
    denied = "".join(f'  - action: {action}\n    resource: "*"\n    effect: deny\n'
                     for action in actions)
    return (f"---\ndescription: {json.dumps(description.group(1).strip(), ensure_ascii=False)}\n"
            f"mode: subagent\npermissions:\n{denied}---\n{body}")


def iter_opencode(home: str, python: str):
    """Yield (path below the opencode config directory, text) for everything it installs.

    `home` is the installed `cca-audit/` directory, which the `/audit-fix` command names, and
    `python` the interpreter the gate plugin runs its guards with. The pipeline, the role
    prompts and the guards are the Claude Code resources, so the two clients run one contract.
    """
    for name, text in _iter_resources("opencode/commands", "*.md"):
        yield f"commands/{name}", text.replace("<cca-home>", home)
    for name, text in _iter_resources("opencode/agents", "*.md"):
        yield f"agents/{name}", text
    for name, text in iter_agents():
        yield f"agents/{name}", opencode_agent(text)
    for name, text in _iter_resources("opencode/plugins", "*.ts"):
        yield f"plugins/{name}", text.replace('"__CCA_PYTHON__"', json.dumps(python))
    pipeline = dict(iter_commands()).get("audit-fix.md")
    if pipeline is not None:
        yield "cca-audit/pipeline.md", pipeline
    for name, text in iter_guides():
        yield f"cca-audit/{name}", text
    for name, text in iter_hooks():
        yield f"cca-audit/hooks/{name}", text
    for name, text in _iter_resources("opencode", "*.py"):
        yield f"cca-audit/hooks/{name}", text


def default_opencode_config_dir() -> pathlib.Path:
    """The global opencode config directory, whose `commands/` opencode discovers."""
    return pathlib.Path.home() / ".config" / "opencode"


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    """Return whether `path` redirects filesystem traversal.

    `Path.is_symlink()` does not detect Windows directory junctions on every
    supported Python version. Junctions carry the reparse-point attribute, so
    inspect `lstat` as well without following the path.
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & reparse_flag)


def _validate_codex_skill_tree(
    skill_dir: pathlib.Path, relative_paths: list[str]
) -> None:
    """Reject redirects and destination conflicts before the first write."""
    if not skill_dir.exists():
        return
    if _is_link_or_reparse(skill_dir):
        raise RuntimeError(f"Codex skill path is a link or reparse point: {skill_dir}")
    if not skill_dir.is_dir():
        raise NotADirectoryError(f"Codex skill path is not a directory: {skill_dir}")

    for current, directories, filenames in os.walk(skill_dir, followlinks=False):
        current_path = pathlib.Path(current)
        for name in [*directories, *filenames]:
            candidate = current_path / name
            if _is_link_or_reparse(candidate):
                raise RuntimeError(
                    f"Codex skill contains a link or reparse point: {candidate}"
                )

    for relative in relative_paths:
        destination = skill_dir.joinpath(*pathlib.PurePosixPath(relative).parts)
        parent = destination.parent
        while parent != skill_dir:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(
                    f"Codex skill destination parent is not a directory: {parent}"
                )
            parent = parent.parent
        if destination.exists() and destination.is_dir():
            raise IsADirectoryError(
                f"Codex skill destination is a directory, expected a file: {destination}"
            )


def _write(dest: pathlib.Path, text: str, result: InstallResult) -> None:
    """Write one file, preserving a differing existing version as `<name>.bak`.

    Mirrors `claude-code/install.sh`'s `install_file`. The backup is
    conditional on the content actually differing: backing up unconditionally
    would drop a `.bak` beside every file on every upgrade, which trains users
    to ignore them -- and the one time it mattered, they would.
    """
    if dest.exists():
        current = dest.read_text(encoding="utf-8")
        if current != text:
            # Never overwrite an earlier backup that differs: it may hold the customization
            # a previous upgrade set aside. Take the next free numbered name instead.
            bak, n = dest.with_suffix(dest.suffix + ".bak"), 1
            while bak.exists() and bak.read_text(encoding="utf-8", errors="replace") != current:
                bak, n = dest.with_suffix(f"{dest.suffix}.bak.{n}"), n + 1
            bak.write_text(current, encoding="utf-8")
            result.backed_up += 1
    dest.write_text(text, encoding="utf-8")
    result.installed += 1


def _warn_on_shadowing_agents(agents_dir: pathlib.Path, result: InstallResult) -> None:
    for existing in sorted(agents_dir.glob("*.md")):
        if existing.name.startswith("cca-"):
            continue  # ours
        try:
            text = existing.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # An unreadable neighbouring file is not this installer's problem,
            # and must not abort an otherwise good install.
            continue
        if _DISPATCHED_NAMES.search(text):
            result.warnings.append(
                f"{existing.name} declares an agent name CCA-Audit also "
                "dispatches; one will shadow the other."
            )


_GUARD_NAME = "cca_pipeline_guard.py"
_STOP_GUARD_NAME = "cca_stop_guard.py"
#: Above cca_gate_core.FINGERPRINT_TIMEOUT_S (30 s). A hook that times out is a
#: non-blocking error in Claude Code, which would let a commit through.
_HOOK_TIMEOUT_S = 60


def _registered_guards(root: pathlib.Path) -> tuple[bool, bool]:
    """Is each guard named by some settings file that would run it? (commit, stop).

    The two are judged independently: Claude Code merges hooks across settings
    files, so the commit guard in `~/.claude/settings.json` and the stop guard in
    `.claude/settings.json` together are fully armed.

    A substring search over the raw text rather than a parse of the hook tree:
    the same guard can legitimately be wired as a bare command, inside a `case`
    wrapper, or via a console script, and a structural check that understood only
    one of those shapes would report a correctly armed guard as missing. The cost
    of the loose check is a false "registered" if the name appears in a comment,
    which produces no warning rather than a wrong one.

    A guard can also run behind a dispatcher: a hook that names one script, which
    runs the guard among others. The text searched therefore includes every script
    a hook names (`_scripts_run_by_hooks`), one level deep.
    """
    candidates = [
        root / ".claude" / "settings.json",
        root / ".claude" / "settings.local.json",
        pathlib.Path.home() / ".claude" / "settings.json",
    ]
    commit = stop = False
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        texts = [text, *_scripts_run_by_hooks(text)]
        commit = commit or any(_GUARD_NAME in t for t in texts)
        stop = stop or any(_STOP_GUARD_NAME in t for t in texts)
    return commit, stop


_SCRIPT_TOKEN = re.compile(r"""[^\s"']+\.py\b""")


def _scripts_run_by_hooks(settings_text: str) -> list[str]:
    """The text of each existing `.py` file a hook in this settings file names.

    A hook names a script in its `command` or in its exec-form `args`; an argument is a
    whole path, so it may hold spaces. Only files that exist are read, so a path to
    nowhere arms nothing.
    """
    try:
        data = json.loads(settings_text)
    except ValueError:
        return []
    events = data.get("hooks") if isinstance(data, dict) else None
    texts: list[str] = []
    for groups in (events.values() if isinstance(events, dict) else ()):
        for group in groups if isinstance(groups, list) else ():
            hooks = group.get("hooks") if isinstance(group, dict) else None
            for hook in hooks if isinstance(hooks, list) else ():
                if not isinstance(hook, dict):
                    continue
                args = hook.get("args")
                tokens = _SCRIPT_TOKEN.findall(str(hook.get("command", "")))
                tokens += [str(a) for a in (args if isinstance(args, list) else ())
                           if str(a).endswith(".py")]
                for token in tokens:
                    script = pathlib.Path(os.path.expanduser(token))
                    try:
                        texts.append(script.read_text(encoding="utf-8"))
                    except (OSError, UnicodeDecodeError):
                        continue
    return texts


def _short_guard_timeouts(root: pathlib.Path) -> list[str]:
    """Registered guard hooks whose explicit timeout is below _HOOK_TIMEOUT_S.

    0.10.x printed a 15 s timeout for the commit guard; 0.11 fingerprints the tree for up
    to 30 s inside it, and a hook that times out fails OPEN. `_registered_guards` only
    sees that a guard is named, so an upgraded settings file kept the 15 s entry and the
    install reported nothing. A hook with no timeout gets Claude Code's default (60 s).
    """
    candidates = [
        root / ".claude" / "settings.json",
        root / ".claude" / "settings.local.json",
        pathlib.Path.home() / ".claude" / "settings.json",
    ]
    found: list[str] = []
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        events = data.get("hooks") if isinstance(data, dict) else None
        for groups in (events.values() if isinstance(events, dict) else ()):
            for group in groups if isinstance(groups, list) else ():
                hooks = group.get("hooks") if isinstance(group, dict) else None
                for hook in hooks if isinstance(hooks, list) else ():
                    if not isinstance(hook, dict):
                        continue
                    command = str(hook.get("command", ""))
                    name = next((n for n in (_GUARD_NAME, _STOP_GUARD_NAME) if n in command),
                                None)
                    timeout = hook.get("timeout")
                    if name and isinstance(timeout, (int, float)) and timeout < _HOOK_TIMEOUT_S:
                        found.append(f"{name} in {path} (timeout {timeout} s)")
    return found


def _shell_matcher_covers(matcher: str, tool: str) -> bool:
    """Whether a PreToolUse matcher selects `tool` (empty and `*` select every tool)."""
    if matcher in ("", "*"):
        return True
    try:
        return re.fullmatch(matcher, tool) is not None
    except re.error:
        return matcher == tool


def _guards_missing(root: pathlib.Path, tool: str) -> list[str]:
    """Settings files that wire the commit guard to no matcher covering `tool`.

    Until 0.17 the snippet printed `"matcher": "Bash"`, so a commit run through the
    PowerShell tool never reached the guard, and `_registered_guards`, which only sees that
    the guard is named, counts such an entry as armed. An entry written before the Edit
    matcher existed likewise never runs the fixer-only edit rule.
    """
    candidates = [
        root / ".claude" / "settings.json",
        root / ".claude" / "settings.local.json",
        pathlib.Path.home() / ".claude" / "settings.json",
    ]
    found: list[str] = []
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        events = data.get("hooks") if isinstance(data, dict) else None
        groups = events.get("PreToolUse") if isinstance(events, dict) else None
        matchers = []
        for group in groups if isinstance(groups, list) else ():
            hooks = group.get("hooks") if isinstance(group, dict) else None
            if any(isinstance(h, dict) and _GUARD_NAME in str(h.get("command", ""))
                   for h in (hooks if isinstance(hooks, list) else ())):
                matchers.append(str(group.get("matcher", "")))
        if matchers and not any(_shell_matcher_covers(m, tool) for m in matchers):
            found.append(f"{_GUARD_NAME} in {path} (matcher {', '.join(matchers)})")
    return found


def hook_snippet(target: str | pathlib.Path = ".") -> str:
    """The settings.json fragment arming the commit guard, its L1 launch check, the stop guard."""
    hooks_dir = pathlib.Path(target).resolve() / ".claude" / "hooks"
    guard = hooks_dir / _GUARD_NAME
    stop = hooks_dir / _STOP_GUARD_NAME
    return json.dumps(
        {
            "hooks": {
                "PreToolUse": [
                    {
                        # A commit can run through either shell tool; the guard reads each
                        # command in its own shell's syntax.
                        "matcher": "Bash|PowerShell",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'python "{guard.as_posix()}"',
                                "timeout": _HOOK_TIMEOUT_S,
                                "statusMessage": "Checking the CCA pipeline gate",
                            }
                        ],
                    },
                    {
                        # Only the fixer agent edits the code under an open run.
                        "matcher": "Edit|Write|MultiEdit|NotebookEdit",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'python "{guard.as_posix()}"',
                                "timeout": _HOOK_TIMEOUT_S,
                                "statusMessage": "Checking the CCA fixer rule",
                            }
                        ],
                    },
                    {
                        # The same guard refuses an L1 auditor launched without the brief.
                        "matcher": "Agent",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'python "{guard.as_posix()}"',
                                "timeout": _HOOK_TIMEOUT_S,
                                "statusMessage": "Checking the CCA L1 brief",
                            }
                        ],
                    },
                    {
                        # And a Skill call that starts /audit-fix with other arguments
                        # than the prompt's command line gave it.
                        "matcher": "Skill",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'python "{guard.as_posix()}"',
                                "timeout": _HOOK_TIMEOUT_S,
                                "statusMessage": "Checking the /audit-fix arguments",
                            }
                        ],
                    },
                ],
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'python "{stop.as_posix()}"',
                                "timeout": _HOOK_TIMEOUT_S,
                                "statusMessage": "Checking the CCA run is finished",
                            }
                        ],
                    }
                ],
            }
        },
        indent=2,
    )


def _packaged_files() -> tuple[list[tuple[str, str]], ...]:
    """The packaged (agents, commands, tools, hooks), refusing a wheel with none of one kind."""
    agents = list(iter_agents())
    commands = list(iter_commands())
    tools = list(iter_tools())
    hooks = list(iter_hooks())
    # A wheel missing its markdown would install "successfully" into an empty
    # .claude/ -- a total, silent failure. Refuse before creating anything.
    if not agents:
        raise RuntimeError(
            "no agent markdown found in the installed package; the wheel is "
            "incomplete -- reinstall with `pip install --force-reinstall cca-audit`"
        )
    if not commands:
        raise RuntimeError(
            "no command markdown found in the installed package; the wheel is "
            "incomplete -- reinstall with `pip install --force-reinstall cca-audit`"
        )
    # Missing checkers fail the same way but quieter still: the install looks
    # complete, and Steps 2.6 and 5.6 then fail as `command not found` mid-run,
    # so the scorecard and the red-state proof are simply absent from the report
    # with nothing saying why. That was the pre-2026-07-24 behaviour of both
    # shell installers, and it is worth refusing rather than reproducing.
    if not tools:
        raise RuntimeError(
            "no pipeline checkers found in the installed package; the wheel is "
            "incomplete -- reinstall with `pip install --force-reinstall cca-audit`"
        )

    # A missing guard fails the quietest way of all: the pipeline still runs,
    # still reports, and simply stops being enforced, so a skipped layer becomes
    # invisible again. That is the exact regression the guard was added to end.
    if not hooks:
        raise RuntimeError(
            "no pipeline guards found in the installed package; the wheel is "
            "incomplete -- reinstall with `pip install --force-reinstall cca-audit`"
        )

    return agents, commands, tools, hooks


def _warn_on_unarmed_guards(root: pathlib.Path, result: InstallResult) -> None:
    """Warn about each guard the settings files leave unregistered, short of time or partial."""
    # Copying the guard into place does not arm it: Claude Code only runs a hook
    # that settings.json names. Saying so here is the difference between an
    # installed guard and an installed guard that guards -- and the two are
    # indistinguishable from the install output otherwise.
    commit_armed, stop_armed = _registered_guards(root)
    if not commit_armed and not stop_armed:
        result.warnings.append(
            "the commit guard and stop guard are installed but not registered; add "
            "the hooks from `cca-audit install --print-hook` to your settings.json, or "
            "the pipeline's layers stay advisory"
        )
    elif not commit_armed:
        result.warnings.append(
            "the commit guard is installed but not registered; add the PreToolUse "
            "hook from `cca-audit install --print-hook` to your settings.json, or "
            "the pipeline's layers stay advisory"
        )
    elif not stop_armed:
        result.warnings.append(
            "the stop guard is installed but not registered (the commit guard is); add "
            "the Stop hook from `cca-audit install --print-hook` to your settings.json, "
            "or a run can end half done without anything noticing"
        )
    for entry in _short_guard_timeouts(root):
        result.warnings.append(
            f"{entry} is below {_HOOK_TIMEOUT_S} s; the guard can now take up to 30 s and a "
            "hook that times out lets the commit through. Replace the entry with the "
            "output of `cca-audit install --print-hook`"
        )
    for entry in _guards_missing(root, "PowerShell"):
        result.warnings.append(
            f"{entry} does not cover the PowerShell tool, so a commit run through it is not "
            "checked. Replace the entry with the output of `cca-audit install --print-hook`"
        )
    for entry in _guards_missing(root, "Edit"):
        result.warnings.append(
            f"{entry} does not cover the Edit and Write tools, so the orchestrator can apply a "
            "fix itself instead of a fixer agent. Add the Edit entry from `cca-audit install "
            "--print-hook`"
        )


def install(target: str | pathlib.Path = ".") -> InstallResult:
    """Install the agents, commands and pipeline checkers into `<target>/.claude/`.

    Returns an `InstallResult` rather than printing, so the behaviour is
    testable without capturing stdout and the CLI owns all presentation.
    """
    root = pathlib.Path(target)
    if root.exists() and not root.is_dir():
        raise NotADirectoryError(f"install target is not a directory: {root}")

    agents, commands, tools, hooks = _packaged_files()

    guides_dir = root / ".claude" / "guides"
    guides_dir.mkdir(parents=True, exist_ok=True)
    agents_dir = root / ".claude" / "agents"
    commands_dir = root / ".claude" / "commands"
    tools_dir = root / ".claude" / "tools"
    hooks_dir = root / ".claude" / "hooks"
    agents_dir.mkdir(parents=True, exist_ok=True)
    commands_dir.mkdir(parents=True, exist_ok=True)
    tools_dir.mkdir(parents=True, exist_ok=True)
    hooks_dir.mkdir(parents=True, exist_ok=True)

    result = InstallResult()
    # Check *before* writing: afterwards our own cca-*.md files are present and
    # a pre-existing collision is harder to attribute.
    _warn_on_shadowing_agents(agents_dir, result)

    for name, text in iter_guides():
        _write(guides_dir / name, text, result)
    for name, text in agents:
        _write(agents_dir / name, text, result)
    for name, text in commands:
        _write(commands_dir / name, text, result)
    for name, text in tools:
        _write(tools_dir / name, text, result)
    for name, text in hooks:
        _write(hooks_dir / name, text, result)

    _warn_on_unarmed_guards(root, result)

    return result


#: The operator's own instructions beside the Codex skill. `SKILL.md` tells Codex to read it; the
#: install copies the existing skill tree first and writes only the package's files, so it keeps
#: this one, and refuses a package that would ship it.
CODEX_LOCAL_FILE = "references/local.md"


def _codex_skill_files() -> list[tuple[str, str]]:
    """The complete Codex skill as (path, text), refusing a package that ships it wrong."""
    files = list(iter_codex_skill())
    paths = [name for name, _ in files]
    required = {
        "SKILL.md",
        "agents/openai.yaml",
        "references/pipeline.md",
        "references/qwen-tests.md",
        "scripts/cca_scorecard.py",
        "scripts/cca_tautology_check.py",
        *(f"references/agents/{name}" for name in _REQUIRED_CODEX_AGENT_FILES),
    }
    missing = sorted(required.difference(paths))
    if missing:
        raise RuntimeError(
            "Codex skill resources are incomplete; missing "
            + ", ".join(missing)
            + ". Reinstall with `pip install --force-reinstall cca-audit`."
        )
    if len(paths) != len(set(paths)):
        raise RuntimeError("Codex skill resources contain duplicate destination paths")
    if CODEX_LOCAL_FILE in paths:
        raise RuntimeError(
            f"Codex skill resources ship {CODEX_LOCAL_FILE}, the operator's own file that the "
            "install must never overwrite"
        )
    return files


def install_codex(target: str | pathlib.Path | None = None) -> InstallResult:
    """Install the CCA skill below a Codex skills root.

    `target` names the skills directory, not the final skill directory. When it
    is omitted, use `$CODEX_HOME/skills` or `~/.codex/skills`, matching Codex's
    discovery contract.
    """
    skills_root = pathlib.Path(target) if target is not None else default_codex_skills_root()
    if skills_root.exists() and not skills_root.is_dir():
        raise NotADirectoryError(f"Codex skills target is not a directory: {skills_root}")
    skills_root.mkdir(parents=True, exist_ok=True)
    skills_root = skills_root.resolve(strict=True)

    files = _codex_skill_files()
    skill_dir = skills_root / _CODEX_SKILL_NAME
    _validate_codex_skill_tree(skill_dir, [name for name, _ in files])

    stage_dir = pathlib.Path(
        tempfile.mkdtemp(prefix=f".{_CODEX_SKILL_NAME}-stage-", dir=skills_root)
    )
    old_dir: pathlib.Path | None = None
    committed = False
    result = InstallResult()
    try:
        if skill_dir.exists():
            shutil.copytree(skill_dir, stage_dir, dirs_exist_ok=True)
        for relative, text in files:
            destination = stage_dir.joinpath(*pathlib.PurePosixPath(relative).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            _write(destination, text, result)

        if skill_dir.exists():
            old_dir = pathlib.Path(
                tempfile.mkdtemp(prefix=f".{_CODEX_SKILL_NAME}-old-", dir=skills_root)
            )
            old_dir.rmdir()
            os.replace(skill_dir, old_dir)
        try:
            os.replace(stage_dir, skill_dir)
            committed = True
        except OSError:
            if old_dir is not None and old_dir.exists() and not skill_dir.exists():
                try:
                    os.replace(old_dir, skill_dir)
                except OSError as rollback_error:
                    raise RuntimeError(
                        "Codex skill update failed and automatic rollback also failed; "
                        f"the previous skill is preserved at {old_dir}"
                    ) from rollback_error
                else:
                    old_dir = None
            raise
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        if committed and old_dir is not None and old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)
    return result


def install_opencode(target: str | pathlib.Path | None = None) -> InstallResult:
    """Install `/audit-fix`, `/cca-lite`, the agents and the gate plugin into an opencode config.

    `target` is an opencode config directory: the global one by default, or a project's
    `.opencode/`. A differing existing file is kept as `<name>.bak`. The plugin runs its guards
    with this interpreter, the one that has `cca_checks`.
    """
    config_dir = pathlib.Path(target) if target is not None else default_opencode_config_dir()
    if config_dir.exists() and not config_dir.is_dir():
        raise NotADirectoryError(f"opencode config target is not a directory: {config_dir}")
    home = (config_dir.resolve() / "cca-audit").as_posix()
    files = list(iter_opencode(home, sys.executable))
    required = {
        "commands/audit-fix.md", "commands/cca-lite.md", "agents/cca-orchestrator.md",
        "plugins/cca-gate.ts", "cca-audit/pipeline.md",
        "cca-audit/hooks/cca_opencode_gate.py",
        *(f"cca-audit/hooks/{name}" for name in HOOK_FILES),
        *(f"agents/{name}" for name in _REQUIRED_CODEX_AGENT_FILES),
    }
    missing = sorted(required.difference(path for path, _ in files))
    if missing:
        raise RuntimeError(
            "opencode resources are incomplete; missing " + ", ".join(missing)
            + ". Reinstall with `pip install --force-reinstall cca-audit`."
        )
    result = InstallResult()
    for relative, text in files:
        destination = config_dir.joinpath(*pathlib.PurePosixPath(relative).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write(destination, text, result)
    return result
