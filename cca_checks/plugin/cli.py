"""The `cca-audit` console script for Claude Code, Codex and opencode.

`pip install cca-audit && cca-audit install` is the primary install path. It
replaces `curl ... | bash` -- not because the shell script was wrong, but
because piping a network fetch into a shell is a install step a large share of
developers will decline outright, and that refusal is invisible: it looks like
disinterest, not like a blocked install.

`main()` returns an exit code instead of calling `sys.exit`, so tests can
assert on it directly. The generated console-script shim propagates whatever
we return.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from importlib import metadata

from .installer import (
    InstallResult,
    default_codex_skills_root,
    default_opencode_config_dir,
    hook_snippet,
    install_codex,
    install_opencode,
)
from .installer import install as install_plugin


def _version() -> str:
    try:
        return metadata.version("cca-audit")
    except metadata.PackageNotFoundError:
        # Running from a source checkout that was never pip-installed. That is
        # a normal developer state, not an error -- do not crash a --version.
        return "unknown (not installed)"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cca-audit",
        description=(
            "Install CCA-Audit for Claude Code or install the native audit+fix "
            "skill for Codex."
        ),
    )
    parser.add_argument("--version", action="store_true", help="print the installed version")

    sub = parser.add_subparsers(dest="command")
    install_cmd = sub.add_parser(
        "install",
        help="copy the agents and commands into <target>/.claude/",
        description=(
            "Copies the auditor agents and the /audit-fix command into "
            "<target>/.claude/. Existing files that you have customized are "
            "preserved as <name>.md.bak before being replaced."
        ),
    )
    install_cmd.add_argument(
        "--target",
        default=".",
        help="project directory to install into (default: the current directory)",
    )
    install_cmd.add_argument(
        "--print-hook",
        action="store_true",
        help=(
            "print the settings.json fragment that arms the commit guard and the "
            "stop guard, and install nothing"
        ),
    )
    codex_cmd = sub.add_parser(
        "install-codex",
        help="install the audit+fix skill into Codex",
        description=(
            "Installs the CCA audit+fix skill, canonical auditor prompts, and "
            "verification helpers into the Codex user skills directory."
        ),
    )
    codex_cmd.add_argument(
        "--target",
        default=None,
        help=(
            "Codex skills directory (default: $CODEX_HOME/skills, or "
            "~/.codex/skills when CODEX_HOME is unset)"
        ),
    )
    opencode_cmd = sub.add_parser(
        "install-opencode",
        help="install /audit-fix, /cca-lite, the agents and the gate plugin into opencode",
        description=(
            "Installs into an opencode config directory: /audit-fix (the full pipeline, "
            "with its auditor agents and the cca-gate plugin that runs the CCA guards), and "
            "/cca-lite (a single agent audit settled by the cca_checks tools only)."
        ),
    )
    opencode_cmd.add_argument(
        "--target",
        default=None,
        help=(
            "opencode config directory (default: ~/.config/opencode; a project's "
            ".opencode/ installs it for that project only)"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    if args.version:
        print(_version())
        return 0

    if args.command not in {"install", "install-codex", "install-opencode"}:
        # Bare invocation. Help on stdout is right for `--help`, but here the
        # user asked for nothing actionable -- exit non-zero so a shell chain
        # (`cca-audit && ...`) does not proceed as though something happened.
        parser.print_help()
        return 2

    if args.command == "install" and args.print_hook:
        # Deliberately the only thing this path does. Printing a config fragment
        # and silently editing the user's settings.json are different acts, and a
        # tool that arms a commit-blocking hook without being asked is one nobody
        # should install twice.
        print(hook_snippet(args.target))
        hooks_dir = pathlib.Path(args.target).resolve() / ".claude" / "hooks"
        missing = [name for name in ("cca_pipeline_guard.py", "cca_stop_guard.py",
                                     "cca_gate_core.py") if not (hooks_dir / name).is_file()]
        if missing:
            # A registered Stop hook whose script is absent exits 2 (python cannot open
            # it), which Claude Code reads as "do not stop": every turn end is refused.
            print(f"warning: {', '.join(missing)} not installed in {hooks_dir}; run "
                  f"`cca-audit install --target {args.target}` before adding these hooks, "
                  "or the Stop hook will refuse every turn end", file=sys.stderr)
        return 0

    if args.command == "install-opencode":
        return _install_opencode(args.target)

    is_codex = args.command == "install-codex"
    try:
        result = (
            install_codex(args.target)
            if is_codex
            else install_plugin(args.target)
        )
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        # An incomplete wheel. Distinct from a bad argument, and worth an exit
        # code the user can distinguish in a script.
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except OSError as exc:
        if not is_codex:
            raise
        print(f"error: Codex skill installation failed: {exc}", file=sys.stderr)
        return 1

    _report_install(args.target, result, is_codex)
    return 0


def _report_install(target: str | None, result: InstallResult, is_codex: bool) -> None:
    """Print what an install into Claude Code or Codex did, its warnings, and what to do next."""
    if is_codex:
        skills_root = (
            default_codex_skills_root()
            if target is None
            else target
        )
        print(f"Installed {result.installed} file(s) into {skills_root}/cca-audit/")
    else:
        print(f"Installed {result.installed} file(s) into {target}/.claude/")
    if result.backed_up:
        print(
            f"  {result.backed_up} customized file(s) were replaced; "
            "the previous versions are kept as *.bak"
        )
    for warning in result.warnings:
        print(f"  WARNING: {warning}", file=sys.stderr)

    print("")
    if is_codex:
        print("Start a new Codex task, then say `audit+fix` to audit your changes.")
    else:
        print("Run /audit-fix in Claude Code from this project to audit your changes.")
    print("For the deterministic verification layer, also install:")
    print("    pip install 'cca-audit[verify]'  # pyright, pytest, hypothesis, mpmath, tree-sitter")
    print("    pipx install semgrep              # taint checks; deliberately not in [verify]")


def _install_opencode(target: str | None) -> int:
    try:
        result = install_opencode(target)
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    config_dir = default_opencode_config_dir() if target is None else target
    print(f"Installed {result.installed} file(s) into {config_dir}")
    if result.backed_up:
        print(f"  {result.backed_up} customized file(s) were replaced; "
              "the previous versions are kept as *.bak")
    print("")
    print("In opencode, from your project: /audit-fix runs the full pipeline with its")
    print("auditor agents; /cca-lite runs a single agent audit with no independent review.")
    print(f"The gate plugin runs its guards with {sys.executable}; both commands call")
    print("`python -m cca_checks`, so opencode's shell must reach that same Python.")
    print("Restart opencode to load the plugin. See docs/opencode.md.")
    return 0
