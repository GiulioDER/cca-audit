"""Cargo's own files stay out of the audit gate's sight, and a `Cargo.lock` the gate can see is not
written.

Each red proof below is one line of the production code changed by hand and the assertion seen to
fail with cargo installed.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest
from test_fix_runs import git

from cca_checks import cargo_repro, cargo_workspace, clippy_check
from cca_checks import pipeline_state as ps

PANIC = "index out of bounds"
LOCK = 'version = 3\n\n[[package]]\nname = "demo"\nversion = "0.1.0"\n'
STALE = LOCK.replace("0.1.0", "0.0.9")

needs_cargo = pytest.mark.skipif(
    shutil.which("cargo") is None,
    reason="cargo is not installed; ci.yml installs it and "
           "tests/test_ci_contract.py asserts that it does",
)


def crate(repo: pathlib.Path, *, lock: str | None = LOCK, ignore: str = "") -> pathlib.Path:
    """A crate `demo` in `repo`, with a test that panics; the path of that test."""
    files = {
        "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub fn first(v: &[u8]) -> u8 { v[0] }\n",
        "tests/t_F.rs": "#[test]\nfn t() { demo::first(&[]); }\n",
        ".gitignore": ".claude/\n" + ignore,
    }
    if lock is not None:
        files["Cargo.lock"] = lock
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return repo / "tests/t_F.rs"


def repro(repo, test, expected=PANIC):
    """The verdict on `test`, once the gate is known to see no change made by it."""
    before = ps.core.fingerprint(repo)
    verdict = cargo_repro.run_repro("F", str(test), expected)
    assert before is not None and ps.core.fingerprint(repo) == before
    return verdict


@needs_cargo
def test_a_build_the_gate_would_see_goes_elsewhere(git_repo):
    """Red proof: with `if workspace.own_directories:` in `run_repro` made `if True:`, the
    fingerprint assertion of `repro` failed."""
    verdict = repro(git_repo, crate(git_repo))
    assert verdict.verdict == "CONFIRMED", verdict.evidence
    assert not (git_repo / "target").exists()


@needs_cargo
def test_an_ignored_target_directory_is_used_as_it_is(git_repo):
    """Invariant: a cold build of every dependency costs minutes, so a directory the gate cannot see
    keeps its cache.

    Red proof: with `if workspace.own_directories:` made `if False:`, the `is_dir()` assertion failed.
    """
    verdict = repro(git_repo, crate(git_repo, ignore="target/\n"))
    assert verdict.verdict == "CONFIRMED", verdict.evidence
    assert (git_repo / "target/debug").is_dir()


@needs_cargo
def test_the_projects_own_build_directory_counts_too(git_repo, monkeypatch):
    """Invariant: cargo's `build.build-dir` is a second place it writes to. Cargo reads the project's
    settings from the directory it is started in.

    Red proof: with `inspect` looking at the target directory only, the fingerprint assertion of
    `repro` failed.
    """
    monkeypatch.chdir(git_repo)
    test = crate(git_repo, ignore="target/\n")
    (git_repo / ".cargo").mkdir()
    (git_repo / ".cargo/config.toml").write_text('[build]\nbuild-dir = "out"\n', encoding="utf-8")
    assert repro(git_repo, test).verdict == "CONFIRMED"
    assert not (git_repo / "out").exists()


def test_a_tracked_file_in_an_ignored_directory_is_seen(git_repo):
    """Invariant: git goes on tracking a file its ignore rules cover.

    Red proof: without `or tracked.stdout` in `_seen_by_git`, the last assertion failed.
    """
    crate(git_repo, ignore="target/\n")
    assert not cargo_workspace._seen_by_git(str(git_repo), str(git_repo / "target"))
    (git_repo / "target").mkdir()
    (git_repo / "target/kept.txt").write_text("kept", encoding="utf-8")
    git(git_repo, "add", "-f", "target/kept.txt")
    assert cargo_workspace._seen_by_git(str(git_repo), str(git_repo / "target"))


@pytest.mark.parametrize("rules, seen", [
    ("target/*\n", False), ("target/*\n!target/debug\n", True)])
def test_a_directory_ignored_in_part_is_seen(git_repo, rules, seen):
    """Invariant: a project may ignore some of what cargo writes and not the rest.

    Red proof: with `_WRITTEN` cut to `CACHEDIR.TAG`, the second case failed.
    """
    crate(git_repo, ignore=rules)
    assert cargo_workspace._seen_by_git(str(git_repo), str(git_repo / "target")) is seen


@needs_cargo
@pytest.mark.parametrize("lock", [None, STALE], ids=["missing", "stale"])
def test_a_lock_file_cargo_would_have_to_write_is_left_alone(git_repo, lock):
    """Invariant: the check says so instead, and that is no reproduction even for a finding that
    predicts a word of cargo's refusal.

    Red proof: without `*workspace.lock_flags` the fingerprint assertion of `repro` failed, and
    without the check of `built` for a refusal the evidence assertion failed.
    """
    verdict = repro(git_repo, crate(git_repo, lock=lock), expected="lock")
    assert verdict.verdict == "UNCERTAIN"
    assert "Cargo.lock is missing or out of date" in verdict.evidence
    path = git_repo / "Cargo.lock"
    assert (path.read_text(encoding="utf-8") if path.exists() else None) == lock


@needs_cargo
def test_a_lock_file_changed_during_the_build_keeps_the_change(git_repo):
    """Invariant: a change somebody else makes to `Cargo.lock` during the build is kept. The crate's
    build script stands for that writer: it runs in the first cargo call, so the second one finds the
    change.

    Red proof: without the check of `proc` for a refusal the verdict was CONFIRMED.
    """
    test = crate(git_repo, ignore="target/\n")
    (git_repo / "build.rs").write_text(
        f'fn main() {{ std::fs::write("Cargo.lock", r#"{STALE}"#).unwrap(); }}\n',
        encoding="utf-8")
    verdict = cargo_repro.run_repro("F", str(test), "lock")
    assert (git_repo / "Cargo.lock").read_text(encoding="utf-8") == STALE
    assert verdict.verdict == "UNCERTAIN"
    assert "Cargo.lock is missing or out of date" in verdict.evidence


@needs_cargo
def test_a_missing_lock_file_git_ignores_may_be_written(git_repo):
    """Invariant: a library that ignores its `Cargo.lock` can be checked.

    Red proof: with `--locked` passed always, the verdict was UNCERTAIN.
    """
    verdict = repro(git_repo, crate(git_repo, lock=None, ignore="target/\nCargo.lock\n"))
    assert verdict.verdict == "CONFIRMED", verdict.evidence


@needs_cargo
def test_outside_a_repository_cargo_keeps_its_defaults(tmp_path):
    """Invariant: without a repository there is no gate to disturb.

    Red proof: with `--locked` passed outside a repository, the verdict was UNCERTAIN.
    """
    verdict = cargo_repro.run_repro("F", str(crate(tmp_path, lock=None)), PANIC)
    assert verdict.verdict == "CONFIRMED", verdict.evidence
    assert (tmp_path / "target/debug").is_dir()


def test_clippy_is_told_to_write_neither_the_lock_file_nor_a_build_directory(git_repo, monkeypatch):
    """Red proof: without the lock flags the `--locked` assertion failed, and with `env=None` in
    `run_clippy` the last one."""
    crate(git_repo)
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(clippy_check, "resolve_tool", lambda name: "/usr/bin/cargo")
    monkeypatch.setattr(clippy_check.subprocess, "run", fake_run)
    clippy_check.run_clippy(str(git_repo / "src/lib.rs"), clippy_check.PANIC_LINTS)
    cmd, kw = next(call for call in calls if "clippy" in call[0])
    assert "--locked" in cmd[:cmd.index("--")]
    env = kw["env"] or {}
    assert env.get("CARGO_BUILD_BUILD_DIR") == cmd[cmd.index("--target-dir") + 1]
