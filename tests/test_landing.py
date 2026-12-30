"""Where a fix lands: which branch it is made on, and whether anything may be pushed."""

from __future__ import annotations

import json

import pytest
from conftest import _git

from cca_checks import landing
from cca_checks.bugs.github import GhError


def published(repo, *, github=False) -> str:
    """Make HEAD the tip of the remote's default branch; returns its sha."""
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "branch", "-M", "master")
    _git(repo, "update-ref", "refs/remotes/origin/master", head)
    if github:
        _git(repo, "remote", "add", "origin", "https://github.com/owner/name.git")
    return head


def commit(repo, name="app.py", text="x = 2\n") -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"change {name}")
    return _git(repo, "rev-parse", "HEAD")


def permission(value):
    return lambda args: json.dumps({"viewerPermission": value})


def test_code_on_the_default_branch_lands_as_pull_requests(git_repo):
    """Red 2026-12-25: with the pull request case of `decide` returning kind `commit`, the first
    assertion failed.
    """
    head = published(git_repo)
    assert landing.decide(git_repo) == landing.Landing("pr", head, "master", True)


def test_a_branch_ahead_of_the_default_lands_as_commits(git_repo):
    """Red 2026-12-25: with the last line of `decide` returning kind `pr`, the assertion failed."""
    published(git_repo)
    _git(git_repo, "switch", "-qc", "feature")
    head = commit(git_repo)
    assert landing.decide(git_repo) == landing.Landing("commit", head, "feature", True)


def test_unpushed_work_on_the_default_branch_itself_is_refused(git_repo):
    """Red 2026-12-25: with the default branch refusal in `decide` disabled, `DID NOT RAISE`."""
    published(git_repo)
    commit(git_repo)
    with pytest.raises(landing.LandingError, match="git switch -c"):
        landing.decide(git_repo)


def test_a_detached_head_off_the_default_branch_is_refused(git_repo):
    """Red 2026-12-25: with the detached HEAD refusal in `decide` disabled, `DID NOT RAISE`."""
    published(git_repo)
    _git(git_repo, "switch", "-q", "--detach")
    assert landing.decide(git_repo).start_branch is None
    commit(git_repo)
    with pytest.raises(landing.LandingError, match="detached"):
        landing.decide(git_repo)


@pytest.mark.parametrize("name", ["x$(touch${IFS}P)", "a;b", "a&b", "a`b`", "a'b", "#12"])
def test_a_branch_name_a_shell_would_run_is_refused(git_repo, name):
    """The name is printed inside `git push`, which the client runs as it reads it.

    Red 2026-12-25 with `decide` not checking the name: DID NOT RAISE LandingError, for each.
    Red 2026-12-30 with "then run the refused command again" in `_shell_safe`: the first pattern did
    not match, for each.
    """
    published(git_repo)
    _git(git_repo, "switch", "-qc", name)
    with pytest.raises(landing.LandingError, match="cannot be used in a shell command.*"
                       "work on a branch with a plain name, and start again"):
        landing.decide(git_repo)
    commit(git_repo)
    with pytest.raises(landing.LandingError, match="cannot be used in a shell command"):
        landing.decide(git_repo)


def test_a_default_branch_a_shell_would_run_is_refused(git_repo):
    """`gh pr create --base` names it, and whoever owns the remote chose it.

    Red 2026-12-25 with `default_branch` returning the name unchecked: DID NOT RAISE
    LandingError.
    """
    _git(git_repo, "update-ref", "refs/remotes/origin/a;b", "HEAD")
    _git(git_repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/a;b")
    with pytest.raises(landing.LandingError, match="cannot be used in a shell command"):
        landing.default_branch(git_repo)


@pytest.mark.parametrize("name", ["feature/#12-add", "me@work", "deps/a+b=1", "caff\u00e9"])
def test_an_ordinary_branch_name_is_accepted(git_repo, name):
    """Control: these names passed before the refusal above and must go on passing."""
    published(git_repo)
    _git(git_repo, "switch", "-qc", name)
    commit(git_repo)
    assert landing.decide(git_repo).start_branch == name


def test_a_repository_without_a_remote_gives_each_fix_a_local_branch(git_repo):
    """Red 2026-12-25: with a missing default branch no longer counted as landed in `decide`, the
    kind was `commit`.
    """
    _git(git_repo, "branch", "-M", "trunk")
    found = landing.decide(git_repo)
    assert (found.kind, found.local_only) == ("pr", True)


def test_write_permission_is_what_allows_a_push(git_repo):
    """Red 2026-12-25: with `_may_push` accepting any permission, the READ case was not local
    only.
    """
    published(git_repo, github=True)
    asked = []

    def run(args):
        asked.append(args)
        return json.dumps({"viewerPermission": "WRITE"})

    assert landing.decide(git_repo, run=run).local_only is False
    assert asked == [["repo", "view", "owner/name", "--json", "viewerPermission"]]
    assert landing.decide(git_repo, no_pr=True, run=run).local_only is True
    assert landing.decide(git_repo, run=permission("READ")).local_only is True


@pytest.mark.parametrize("answer", [GhError("not signed in"), "not json", "[]"])
def test_no_answer_from_github_keeps_fixes_local(git_repo, answer):
    """Red 2026-12-25: with `_may_push` returning True on an error, the fixes were not local
    only.
    """
    published(git_repo, github=True)

    def run(args):
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert landing.decide(git_repo, run=run).local_only is True


def test_uncommitted_names_every_change_but_the_runs_own_files(git_repo_tracking_claude):
    """Red 2026-12-25: with `--untracked-files=no`, `notes.txt` was missing from the list."""
    repo = git_repo_tracking_claude
    audits = repo / ".claude" / "audits"
    audits.mkdir(parents=True)
    (audits / "run-state.json").write_text("{}", encoding="utf-8")
    assert landing.uncommitted(repo) == []
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
    (repo / "notes.txt").write_text("mine\n", encoding="utf-8")
    assert sorted(landing.uncommitted(repo)) == ["app.py", "notes.txt"]


def test_a_branch_another_worktree_has_checked_out_is_left_alone(git_repo, tmp_path):
    """The other worktree keeps its branch where it was.

    Red 2026-12-29 on git 2.43.0 against 541dbca: the start got `cca/audit/F-1`.
    """
    old = published(git_repo)
    _git(git_repo, "branch", "cca/audit/F-1")
    base = commit(git_repo)
    _git(git_repo, "worktree", "add", "-q", str(tmp_path / "other"), "cca/audit/F-1")
    assert landing.enter_branch(git_repo, "audit", "F-1", base) == "cca/audit/F-1-2"
    assert landing.current_branch(git_repo) == "cca/audit/F-1-2"
    assert landing.head(git_repo) == base
    assert _git(git_repo, "rev-parse", "cca/audit/F-1") == old


def test_a_branch_exactly_at_the_base_is_not_used_again(git_repo):
    """It holds no work of its own, and it is left as it is all the same.

    Red 2026-12-29: with a branch at `base` used again, the start got `cca/audit/F-1`.
    """
    base = published(git_repo)
    _git(git_repo, "branch", "cca/audit/F-1")
    assert landing.enter_branch(git_repo, "audit", "F-1", base) == "cca/audit/F-1-2"
    assert landing.current_branch(git_repo) == "cca/audit/F-1-2"
    assert landing.head(git_repo) == base
    assert _git(git_repo, "rev-parse", "cca/audit/F-1") == base


def test_a_branch_that_holds_an_earlier_try_is_left_alone(git_repo):
    """Red 2026-12-25: with `enter_branch` reusing any existing branch, the second try got
    `cca/audit/F-1` again.
    """
    base = published(git_repo)
    assert landing.enter_branch(git_repo, "audit", "F-1", base) == "cca/audit/F-1"
    landing.leave(git_repo, "master", base)
    assert landing.enter_branch(git_repo, "audit", "F-1", base) == "cca/audit/F-1-2"
    tried = commit(git_repo)
    assert landing.enter_branch(git_repo, "audit", "F-1", base) == "cca/audit/F-1-3"
    assert landing.head(git_repo) == base
    assert _git(git_repo, "rev-parse", "cca/audit/F-1-2") == tried
