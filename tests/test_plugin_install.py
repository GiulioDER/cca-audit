"""Tests for `cca-audit install` -- the pip-native replacement for `curl | bash`.

Two distinct failure classes are covered here, and they fail at different times:

1. **Packaging.** The agent and command markdown is the product; `cca_checks`
   is only the verifier it shells out to. If those files are missing from the
   wheel, `pip install cca-audit` succeeds, `cca-audit install` succeeds, and
   the user gets an empty `.claude/` -- a silent, total failure that no import
   test can see. `test_every_shipped_*` asserts the invariant (everything in
   the source tree is reachable through `importlib.resources`), not a count.

2. **Overwrite semantics.** `claude-code/README.md` tells users to CONFIGURE
   this tool by editing the very files the installer writes. The install
   surface and the config surface are the same files, so an unconditional
   overwrite makes upgrade == silent config loss. The shell installer solved
   this with a `.bak` copy; this must match it, or the two install paths
   disagree about whether your customizations survive an upgrade.
"""

import json
import pathlib

import pytest

from cca_checks import plugin

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_SRC_AGENTS = _REPO_ROOT / "cca_checks" / "plugin" / "agents"
_SRC_COMMANDS = _REPO_ROOT / "cca_checks" / "plugin" / "commands"
_SRC_TOOLS = _REPO_ROOT / "cca_checks" / "plugin" / "tools"


def test_every_shipped_agent_is_reachable_as_a_package_resource():
    """Every cca-*.md in the source tree must be readable via importlib.resources.

    Asserts set equality against the source tree rather than a hardcoded count:
    a new auditor added tomorrow is covered automatically, and a file that
    stops being packaged is caught even if someone also updates a count.
    """
    on_disk = {p.name for p in _SRC_AGENTS.glob("cca-*.md")}
    packaged = {name for name, _ in plugin.iter_agents()}
    assert on_disk, "no agent markdown found in the source tree -- wrong path?"
    assert packaged == on_disk


def test_every_shipped_command_is_reachable_as_a_package_resource():
    on_disk = {p.name for p in _SRC_COMMANDS.glob("audit-fix*.md")}
    packaged = {name for name, _ in plugin.iter_commands()}
    assert on_disk, "no command markdown found in the source tree -- wrong path?"
    assert packaged == on_disk


def test_every_shipped_checker_is_reachable_as_a_package_resource():
    """The checkers ship or Steps 2.6 and 5.6 break, quietly.

    Both shell installers wrote agents and commands but no tools until
    2026-07-24, while audit-fix.md referenced `$HOME/.claude/tools/cca_*.py` --
    paths nothing in the install path created. The gates then failed as
    `command not found` mid-run, so the scorecard and the red-state proof were
    simply missing from the report with nothing explaining why.
    """
    on_disk = {p.name for p in _SRC_TOOLS.glob("cca_*.py") if not p.name.startswith("test_")}
    packaged = {name for name, _ in plugin.iter_tools()}
    assert on_disk, "no checkers found in the source tree -- wrong path?"
    assert packaged == on_disk


def test_the_checkers_own_tests_are_not_installed():
    """Their tests run in this repo's CI; they have no business in a user's .claude/.

    They do ride along inside the wheel -- the package-data glob is `tools/*.py`,
    and a hardcoded two-file manifest would silently drop a checker added later,
    which is the failure this repo consistently prefers to avoid. `iter_tools`
    filters them instead, so what reaches `.claude/tools/` stays clean.
    """
    packaged = {name for name, _ in plugin.iter_tools()}
    assert packaged, "no checkers packaged at all"
    assert not any(name.startswith("test_") for name in packaged), packaged


def test_packaged_agent_content_is_not_empty():
    """A resource that resolves but reads empty ships a broken agent.

    `importlib.resources` happily returns an empty string for a file that was
    truncated by a packaging mistake, so "it resolved" is not sufficient.
    """
    for name, text in plugin.iter_agents():
        assert text.strip(), f"packaged agent {name} is empty"
        assert text.lstrip().startswith("---"), (
            f"packaged agent {name} lost its YAML frontmatter; Claude Code will "
            "not register an agent without it"
        )


def test_install_writes_agents_commands_and_checkers(tmp_path):
    result = plugin.install(tmp_path)

    agents = {p.name for p in (tmp_path / ".claude" / "agents").glob("*.md")}
    commands = {p.name for p in (tmp_path / ".claude" / "commands").glob("*.md")}
    tools = {p.name for p in (tmp_path / ".claude" / "tools").glob("*.py")}
    hooks = {p.name for p in (tmp_path / ".claude" / "hooks").glob("*.py")}
    guides = {p.name for p in (tmp_path / ".claude" / "guides").glob("*.md")}

    assert agents == {name for name, _ in plugin.iter_agents()}
    assert commands == {name for name, _ in plugin.iter_commands()}
    assert tools == {name for name, _ in plugin.iter_tools()}
    # The commit guard ships with the pipeline it enforces. An install that
    # delivers the layers but not the guard leaves them advisory again, which is
    # indistinguishable from a correct install until a layer is skipped.
    assert hooks == {name for name, _ in plugin.iter_hooks()}
    # DOC-001 deliberately extends the installed resource set with its guide.
    assert guides == {"qwen-tests.md"}
    assert result.installed == len(agents) + len(commands) + len(tools) + len(hooks) + len(guides)
    assert result.backed_up == 0


def test_install_still_ships_the_checkers_as_scripts(tmp_path):
    """The checkers still land in `.claude/tools/`, although audit-fix.md no longer runs them.

    Since 0.11 audit-fix.md runs them as `python -m cca_checks scorecard|tautology`, so
    a stale copy left by an older install can never be the one that runs. The scripts
    still ship for standalone use, and `pipeline start` compares these copies with the
    package's to warn when they have gone stale.
    """
    plugin.install(tmp_path)

    for name in ("cca_scorecard.py", "cca_tautology_check.py"):
        dest = tmp_path / ".claude" / "tools" / name
        assert dest.is_file(), f"{name} missing from .claude/tools/"
        assert dest.read_text(encoding="utf-8").strip(), f"{name} installed empty"


def test_install_is_idempotent_and_does_not_back_up_identical_files(tmp_path):
    """Re-running the installer on an unmodified tree must not litter .bak files.

    The shell installer only backs up when the destination *differs*. A
    version that backed up unconditionally would produce a `.bak` per file on
    every upgrade, which trains users to ignore them -- and the one time a
    `.bak` mattered they would.
    """
    plugin.install(tmp_path)
    second = plugin.install(tmp_path)

    assert second.backed_up == 0
    assert not list((tmp_path / ".claude" / "agents").glob("*.bak"))


def test_install_preserves_a_customized_file_as_bak(tmp_path):
    """The configuration surface IS the install surface -- customization must survive."""
    plugin.install(tmp_path)
    target = tmp_path / ".claude" / "agents" / "cca-bug-auditor.md"
    customized = target.read_text(encoding="utf-8") + "\n# my local tweak\n"
    target.write_text(customized, encoding="utf-8")

    result = plugin.install(tmp_path)

    assert result.backed_up == 1
    assert target.with_suffix(".md.bak").read_text(encoding="utf-8") == customized
    # and the fresh version actually landed
    assert "# my local tweak" not in target.read_text(encoding="utf-8")


def test_install_reports_a_shadowing_agent_name(tmp_path):
    """A pre-existing agent declaring a name we dispatch silently shadows ours.

    Our files are named `cca-*.md` but their frontmatter `name:` is generic
    (`bug-auditor`, ...), so a project that already defines one of those names
    has a collision that a filename glob cannot see. The shell installer warns;
    so must this one.
    """
    agents_dir = tmp_path / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "my-own.md").write_text("---\nname: bug-auditor\n---\n", encoding="utf-8")

    result = plugin.install(tmp_path)

    assert any("my-own.md" in w for w in result.warnings), result.warnings


def test_install_does_not_warn_about_our_own_files(tmp_path):
    """cca-*.md files are ours; re-running must not warn about the ones we just wrote."""
    plugin.install(tmp_path)
    result = plugin.install(tmp_path)
    # The unregistered-guard warning is expected here and is asserted on its own
    # below: a temp directory has no settings.json, so the guard is genuinely
    # installed-but-not-armed. Filtering it rather than dropping the assertion
    # keeps this test's actual subject, agent-name shadowing, still tested.
    shadowing = [w for w in result.warnings if "commit guard" not in w]
    assert shadowing == []


def test_install_warns_when_the_commit_guard_is_not_registered(tmp_path, monkeypatch):
    """Copying the guard into place does not arm it; only settings.json does.

    Without this warning an install reports complete success while the pipeline's
    layers remain exactly as advisory as they were before the guard existed --
    the failure mode is silence, which is the one this whole mechanism replaces.

    `Path.home` is redirected because the registration check legitimately reads
    the user's own settings.json: on a machine where the developer has already
    armed the guard globally, an un-redirected test would pass for a reason that
    has nothing to do with the code under test.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    result = plugin.install(tmp_path)
    assert any("commit guard" in w for w in result.warnings), result.warnings

    settings = tmp_path / ".claude" / "settings.json"
    settings.write_text(plugin.hook_snippet(tmp_path), encoding="utf-8")
    rearmed = plugin.install(tmp_path)
    assert not any("commit guard" in w for w in rearmed.warnings), rearmed.warnings

    settings.write_text('{"x": "cca_pipeline_guard.py"}', encoding="utf-8")
    # Red 2026-10-10: `_registered_guards` ignored the stop guard; the next line failed.
    half = plugin.install(tmp_path)
    assert any("stop guard" in w for w in half.warnings), half.warnings


def test_the_two_guards_may_live_in_different_settings_files(tmp_path, monkeypatch):
    """Claude Code merges hooks across settings files, so split registration is armed.

    Mutation: require both names in one file (the 2dd581f code). Fails: a false
    warning about a fully armed pair.

    Red 2026-10-10: that mutation; failed at the
    `assert not any("guard" in w and "registered" in w ...)` line.
    """
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(
        '{"x": "cca_pipeline_guard.py"}', encoding="utf-8"
    )
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: home))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        '{"x": "cca_stop_guard.py"}', encoding="utf-8"
    )
    result = plugin.install(tmp_path)
    assert not any("guard" in w and "registered" in w for w in result.warnings), result.warnings


def _dispatcher_settings(tmp_path, dispatcher_text):
    """A settings file whose PreToolUse hook runs one dispatcher script, exec form."""
    dispatcher = tmp_path / "hooks dir" / "hook_dispatch.py"
    dispatcher.parent.mkdir()
    dispatcher.write_text(dispatcher_text, encoding="utf-8")
    settings = {"hooks": {
        "PreToolUse": [{"matcher": "Bash|PowerShell|Agent|Skill", "hooks": [
            {"type": "command", "command": "python", "args": ["-P", str(dispatcher)]}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "python cca_stop_guard.py"}]}],
    }}
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")


def test_a_commit_guard_run_by_a_dispatcher_script_is_registered(tmp_path, monkeypatch):
    """Invariant: a commit guard that a hook runs through a dispatcher script is armed.

    Failure mode: the installer searched only the settings text, so a guard wired
    behind `hook_dispatch.py` was reported as not registered, and following the
    warning would run the guard twice per tool call.

    Red 2026-12-11: baseline origin/master 3843210 (`_registered_guards` without
    `_scripts_run_by_hooks`); failed at the `assert not any("commit guard" ...)` line.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    _dispatcher_settings(tmp_path, 'GUARDS = ("cca_pipeline_guard.py",)\n')
    result = plugin.install(tmp_path)
    assert not any("commit guard" in w for w in result.warnings), result.warnings


def test_a_dispatcher_that_does_not_run_the_commit_guard_still_warns(tmp_path, monkeypatch):
    """Invariant: a hook-named script counts only if it names the commit guard.

    Red 2026-12-11: mutation in `_registered_guards` arming the commit guard whenever a
    hook names any readable script (`len(texts) > 1`); failed at the
    `assert any("commit guard is installed but not registered" ...)` line.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    _dispatcher_settings(tmp_path, 'GUARDS = ("other_guard.py",)\n')
    result = plugin.install(tmp_path)
    assert any("commit guard is installed but not registered" in w for w in result.warnings), \
        result.warnings


def test_a_missing_stop_guard_is_named_on_its_own(tmp_path, monkeypatch):
    """Only the stop guard missing: say so, and say what it costs.

    Red 2026-10-10: the `elif not stop_armed` branch removed; failed at the
    first `assert any("stop guard is installed but not registered" ...)` line.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        '{"x": "cca_pipeline_guard.py"}', encoding="utf-8"
    )
    result = plugin.install(tmp_path)
    assert any("stop guard is installed but not registered" in w for w in result.warnings)
    assert any("end half done" in w for w in result.warnings), result.warnings


def test_hook_snippet_arms_both_hooks(tmp_path):
    """Red 2026-10-10: the Stop command pointed at the commit guard; failed at the
    `cca_stop_guard.py in ...` assert."""
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]
    assert "cca_pipeline_guard.py" in snippet["PreToolUse"][0]["hooks"][0]["command"]
    assert "cca_stop_guard.py" in snippet["Stop"][0]["hooks"][0]["command"]
    assert "matcher" not in snippet["Stop"][0]


def test_hook_snippet_arms_the_l1_launch_check(tmp_path):
    """Invariant: the snippet routes `Agent` launches through the guard too, with the same
    fail-closed timeout, so an L1 auditor launched without the brief is refused.

    Red 2026-10-28: mutation deleting the `"matcher": "Agent"` entry from
    `installer.hook_snippet`; failed at `assert agent` ([] is falsy).
    """
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]
    agent = [e for e in snippet["PreToolUse"] if e.get("matcher") == "Agent"]
    assert agent
    assert "cca_pipeline_guard.py" in agent[0]["hooks"][0]["command"]
    assert agent[0]["hooks"][0]["timeout"] > 30


def test_hook_snippet_routes_both_shell_tools_through_the_commit_guard(tmp_path):
    """BUG-002. Invariant: a commit run through the PowerShell tool reaches the guard too.

    Red 2026-11-20: baseline 1db5bbe (`"matcher": "Bash"`); failed at `assert shells`
    for "PowerShell" ([] is falsy).
    """
    import re
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]
    for tool in ("Bash", "PowerShell"):
        shells = [e for e in snippet["PreToolUse"] if re.fullmatch(e.get("matcher", ""), tool)]
        assert shells, tool
        assert "cca_pipeline_guard.py" in shells[0]["hooks"][0]["command"]


def test_install_warns_about_a_commit_guard_wired_to_bash_only(tmp_path, monkeypatch):
    """DEPLOY-001. Invariant: an armed commit guard whose matchers do not cover the
    PowerShell tool is reported; one that does is not.
    Failure mode: a settings file written from the 0.16 snippet (`"matcher": "Bash"`)
    counted as armed, so a commit through the PowerShell tool stayed unchecked with no
    warning.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    snippet = json.loads(plugin.hook_snippet(tmp_path))
    snippet["hooks"]["PreToolUse"][0]["matcher"] = "Bash"
    settings.write_text(json.dumps(snippet), encoding="utf-8")
    warnings = plugin.install(tmp_path).warnings
    assert any("does not cover the PowerShell tool" in w for w in warnings), warnings
    settings.write_text(plugin.hook_snippet(tmp_path), encoding="utf-8")
    warnings = plugin.install(tmp_path).warnings
    assert not any("does not cover the PowerShell tool" in w for w in warnings), warnings


def test_hook_snippet_timeouts_exceed_the_fingerprint_bound(tmp_path):
    """Review Focus 5. A hook that times out fails open. Baseline d2317de: 15 s. Red there.

    Red 2026-10-10: PreToolUse timeout set back to 15; failed at the
    `> ps.core.FINGERPRINT_TIMEOUT_S` assert.
    """
    from cca_checks import pipeline_state as ps
    snippet = json.loads(plugin.hook_snippet(tmp_path))["hooks"]
    for event in ("PreToolUse", "Stop"):
        assert snippet[event][0]["hooks"][0]["timeout"] > ps.core.FINGERPRINT_TIMEOUT_S


def test_install_creates_the_target_tree_when_absent(tmp_path):
    target = tmp_path / "brand" / "new" / "project"
    plugin.install(target)
    assert (target / ".claude" / "agents").is_dir()
    assert (target / ".claude" / "commands").is_dir()


def test_install_refuses_a_target_that_is_a_file(tmp_path):
    """Fail loudly rather than raising a confusing mkdir error deep in the call."""
    bogus = tmp_path / "not-a-dir"
    bogus.write_text("", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        plugin.install(bogus)
