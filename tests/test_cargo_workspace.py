"""Cargo's own files stay out of the audit gate's sight, and a `Cargo.lock` the gate can see is not
written.

Each red proof below is a change made by hand to the production code, and the assertion seen to fail.
"""

from __future__ import annotations

import json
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


def fake_cargo(monkeypatch, **metadata) -> list[str]:
    """Answer every cargo command with `metadata` as JSON; the git subcommands run from then on."""
    run, asked = subprocess.run, []

    def fake_run(cmd, **kw):
        if cmd[0] == "cargo":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(metadata), stderr="")
        asked.append(next(arg for arg in cmd[3:] if not arg.startswith("-")))
        return run(cmd, **kw)

    monkeypatch.setattr(cargo_workspace.subprocess, "run", fake_run)
    return asked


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
    assert not cargo_workspace._seen_by_git(str(git_repo / "target"))
    (git_repo / "target").mkdir()
    (git_repo / "target/kept.txt").write_text("kept", encoding="utf-8")
    git(git_repo, "add", "-f", "target/kept.txt")
    assert cargo_workspace._seen_by_git(str(git_repo / "target"))


@pytest.mark.parametrize("rules, seen", [
    ("target/*\n", False), ("target/*\n!target/debug\n", True)])
def test_a_directory_ignored_in_part_is_seen(git_repo, rules, seen):
    """Invariant: a project may ignore some of what cargo writes and not the rest.

    Red proof: with `_WRITTEN` cut to `CACHEDIR.TAG`, the second case failed, and so it did with
    `_ignored` looking at the exit code only.
    """
    crate(git_repo, ignore=rules)
    assert cargo_workspace._seen_by_git(str(git_repo / "target")) is seen


@pytest.mark.parametrize("home, target, ignore, own", [
    ("outer/sub", "outer/out", "", False),
    ("plain", "outer/out", "", False),
    ("outer/sub", "outer/out", "out/\n", True),
    ("outer/sub", "elsewhere/out", "", True),
], ids=["nested-crate", "crate-in-no-repository", "ignored-by-the-outer", "target-in-no-repository"])
def test_the_repository_that_holds_the_target_directory_is_asked(
        tmp_path, monkeypatch, home, target, ignore, own):
    """Invariant: a crate may build into another repository than its own, and that one sees the files.

    Red proof: with `if _repository(directory) == tree` added to the `any` of `inspect`, so that only
    the crate's repository counted, the assertion failed in the first two cases.
    """
    outer = tmp_path / "outer"
    for repo in (outer, outer / "sub"):
        repo.mkdir()
        git(repo, "init", "-q")
    (outer / ".gitignore").write_text(ignore, encoding="utf-8")
    root = tmp_path / home
    root.mkdir(exist_ok=True)
    fake_cargo(monkeypatch, workspace_root=str(root), target_directory=str(tmp_path / target))
    found = cargo_workspace.inspect("cargo", str(root / "Cargo.toml"))
    assert found.own_directories is own


@pytest.mark.parametrize("case", ["git-dir", "ceiling", "dangling-git-file", "bare-repository"])
def test_a_directory_git_cannot_judge_counts_as_seen(git_repo, monkeypatch, case):
    """Invariant: when git cannot say which repository holds a directory, it counts as seen.

    Red proof: without the `GIT_DIR` check of `_repository` the first case failed, without
    `and not entry` the next two, and with `return top is None` made `return False` the last three.
    """
    target = git_repo / "target"
    target.mkdir()
    if case == "git-dir":
        (git_repo / ".git").rename(git_repo / "meta")
        monkeypatch.setenv("GIT_DIR", "meta")
    elif case == "ceiling":
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(git_repo))
    elif case == "dangling-git-file":
        (target / ".git").write_text("gitdir: nowhere", encoding="utf-8")
    else:
        git(target, "init", "-q", "--bare")
    fake_cargo(monkeypatch, workspace_root=str(git_repo), target_directory=str(target))
    found = cargo_workspace.inspect("cargo", str(git_repo / "Cargo.toml"))
    assert found.own_directories is False


@pytest.mark.parametrize("build", [None, "target"], ids=["no-build-directory", "the-same"])
def test_git_is_asked_once_about_a_directory(git_repo, monkeypatch, build):
    """Invariant: one directory, one round of questions, and one ignore question for all its names.

    Red proof: with one `check-ignore` for each name and the directory judged twice, the last
    assertion failed; with only `written` made a tuple again, it failed too.
    """
    crate(git_repo, ignore="target/\n")
    asked = fake_cargo(monkeypatch, workspace_root=str(git_repo),
                       target_directory=str(git_repo / "target"),
                       build_directory=build and str(git_repo / build))
    assert cargo_workspace.inspect("cargo", str(git_repo / "Cargo.toml")).own_directories
    assert asked == ["rev-parse", "rev-parse", "ls-files", "check-ignore"]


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

    Red proof: without the check of `proc` for a refusal the evidence assertion failed.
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


@pytest.mark.parametrize("lock, ignore, locked", [
    (LOCK, "", True), (None, "Cargo.lock\n", False)], ids=["present", "missing-and-ignored"])
def test_clippy_is_told_to_write_neither_the_lock_file_nor_a_build_directory(
        git_repo, monkeypatch, lock, ignore, locked):
    """Invariant: clippy too may create a missing lock file that git ignores.

    Red proof: without the lock flags the `--locked` assertion failed, with a literal `"--locked"` in
    their place it failed in the second case, and with `env=None` in `run_clippy` the last one failed.
    """
    crate(git_repo, lock=lock, ignore=ignore)
    fake_cargo(monkeypatch, workspace_root=str(git_repo), target_directory=str(git_repo / "target"))
    answer, calls = subprocess.run, []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return answer(cmd, **kw)

    monkeypatch.setattr(clippy_check, "resolve_tool", lambda name: "cargo")
    monkeypatch.setattr(clippy_check.subprocess, "run", fake_run)
    clippy_check.run_clippy(str(git_repo / "src/lib.rs"), clippy_check.PANIC_LINTS)
    cmd, kw = next(call for call in calls if "clippy" in call[0])
    assert ("--locked" in cmd[:cmd.index("--")]) is locked
    env = kw["env"] or {}
    assert env.get("CARGO_BUILD_BUILD_DIR") == cmd[cmd.index("--target-dir") + 1]
