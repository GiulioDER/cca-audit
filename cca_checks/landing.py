"""Where a fix lands: on a branch and pull request of its own, or as a commit on the audited branch.

The git and GitHub half of the fix queue (`fix_queue.py` holds the file and its rules). It creates
and switches local branches and asks GitHub questions through `gh`; it never pushes and never opens
a pull request, which the client does itself, in view of its own permission rules.
"""

from __future__ import annotations

import json
import pathlib
import re
from dataclasses import dataclass

from .bugs.github import GhError, Runner, gh
from .bugs.gitread import GitError, default_ref, git, remote_repo

#: The default branch of a clone with no remote one.
_LOCAL_DEFAULTS = ("refs/heads/main", "refs/heads/master")
_CAN_PUSH = ("ADMIN", "MAINTAIN", "WRITE")
#: A fix's branch is printed inside shell commands, and git allows `;` and `$` in a name.
_PLAIN = re.compile(r"[A-Za-z0-9._/-]+")
#: What a branch somebody else named may hold as well, none of it special to a shell.
_SHELL_SAFE = re.compile(r"[\w.][\w./@+=#-]*")
#: Every path of the repository but for the run's own files.
_USERS_FILES = (":(top)", ":(exclude).claude/audits")


class LandingError(ValueError):
    """The checkout is not in a state a fix can start from or land from."""


@dataclass(frozen=True)
class Landing:
    #: "pr": each fix on a branch of its own. "commit": each fix a commit on `start_branch`.
    kind: str
    #: The commit that was checked out. A queue's fixes start from the default branch as it is when
    #: each of them starts, and from `base` only in a clone that has no default branch.
    base: str
    #: The branch that was checked out; None on a detached HEAD.
    start_branch: str | None
    #: Nothing is pushed: `no-pr`, no GitHub remote, no `gh`, or no write permission.
    local_only: bool


def _git(root, *args: str) -> str:
    try:
        return git(pathlib.Path(root), *args).strip()
    except GitError as exc:
        raise LandingError(str(exc)) from exc


def _succeeds(root, *args: str) -> bool:
    try:
        git(pathlib.Path(root), *args)
    except GitError:
        return False
    return True


def head(root) -> str:
    return _git(root, "rev-parse", "HEAD")


def is_ancestor(root, commit: str, of: str) -> bool:
    return _succeeds(root, "merge-base", "--is-ancestor", commit, of)


def commits_since(root, base: str) -> int:
    return int(_git(root, "rev-list", "--count", f"{base}..HEAD"))


def current_branch(root) -> str | None:
    """The checked out branch; None on a detached HEAD."""
    return _git(root, "branch", "--show-current") or None


def uncommitted(root) -> list[str]:
    """Changed and untracked paths anywhere in the repository, but for the run's own files."""
    out = _git(root, "status", "--porcelain", "--untracked-files=all", "--", *_USERS_FILES)
    return [line[2:].strip() for line in out.splitlines()]


def _default(root) -> str | None:
    remote = default_ref(pathlib.Path(root))
    if remote is not None:
        return _git(root, "rev-parse", "--symbolic-full-name", remote)
    return next((r for r in _LOCAL_DEFAULTS if _succeeds(root, "rev-parse", "--verify", "--quiet",
                                                         r)), None)


def _shell_safe(branch: str) -> str:
    if not _SHELL_SAFE.fullmatch(branch):
        raise LandingError(
            f"branch {branch!r} cannot be used in a shell command as it is, and the commands that "
            "switch to it and push it name it; rename it, or work on a branch with a plain name, "
            "and start again")
    return branch


def default_branch(root) -> str:
    """The short name of the default branch, as a pull request names it."""
    ref = _default(root)
    if ref is None:
        raise LandingError("this clone has no default branch")
    return _shell_safe(re.sub(r"^refs/(heads|remotes/[^/]+)/", "", ref))


def default_tip(root) -> str | None:
    ref = _default(root)
    return _git(root, "rev-parse", ref) if ref else None


def fetch(root) -> str:
    """Bring the default branch up to date. A failure is returned as a note: the caller then
    works with the last known one. Without an origin there is nothing to fetch."""
    if not _succeeds(root, "remote", "get-url", "origin"):
        return ""
    try:
        _git(root, "fetch", "--quiet", "origin")
    except LandingError as exc:
        return f"origin could not be fetched, so its last known state was used ({exc})"
    return ""


def _may_push(root, run: Runner) -> bool:
    repo = remote_repo(pathlib.Path(root))
    if repo is None:
        return False
    try:
        answer = json.loads(run(["repo", "view", repo, "--json", "viewerPermission"]))
    except (GhError, ValueError):
        return False
    return isinstance(answer, dict) and answer.get("viewerPermission") in _CAN_PUSH


def decide(root, *, no_pr: bool = False, run: Runner | None = None) -> Landing:
    """How the fixes of an audit of the commit checked out now will land.

    Code already on the default branch gets a branch and a pull request per fix; a branch's own
    changes get a commit per fix on that branch.
    """
    base, branch, default = head(root), current_branch(root), _default(root)
    if branch is not None:
        _shell_safe(branch)
    local_only = no_pr or not _may_push(root, run or gh)
    if default is None or is_ancestor(root, base, default):
        return Landing("pr", base, branch, local_only)
    if branch is None:
        raise LandingError(
            "HEAD is detached at a commit that is not on the default branch, so the fixes have no "
            "branch to land on; create one with `git switch -c <name>` and start again")
    if default == f"refs/remotes/origin/{branch}":
        raise LandingError(
            f"{branch} is the default branch and holds commits that were never pushed, which every "
            "fix would carry with it; move them to a branch with `git switch -c <name>` and start "
            "again")
    return Landing("commit", base, branch, local_only)


def branch_name(root, run_id: str, finding: str) -> str:
    """The branch of a fix. Refuses an id git cannot name one by, before anything is created."""
    name = f"cca/{run_id}/{finding}"
    if not _PLAIN.fullmatch(name) or not _succeeds(root, "check-ref-format", "--branch",
                                                   name):
        raise LandingError(
            f"finding id {finding!r} cannot name a git branch ({name}); skip it with `python -m "
            "cca_checks pipeline queue skip` and report it")
    return name


def enter_branch(root, run_id: str, finding: str, base: str) -> str:
    """Check out the branch of a fix, created at `base`; returns its name.

    A branch of an earlier try that holds nothing `base` lacks is moved to `base` and used again.
    Any other holds that try's commit, which the next fixer reads, so this try gets the next free
    name.
    """
    stem = name = branch_name(root, run_id, finding)
    attempt = 1
    while _succeeds(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
        if is_ancestor(root, f"refs/heads/{name}", base):
            _git(root, "switch", "--quiet", "--force-create", name, base)
            return name
        attempt += 1
        name = f"{stem}-{attempt}"
    _git(root, "switch", "--quiet", "--create", name, base)
    return name


def leave(root, branch: str | None, commit: str, *, discard: bool = False) -> None:
    """Check out what was checked out before: `branch`, or `commit` on a detached HEAD.

    `discard` throws away changes to the tracked files `uncommitted` looks at, for a caller that
    found none before. The run's own files are not among them, so they keep theirs."""
    if discard:
        _git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--", *_USERS_FILES)
    where = (branch,) if branch is not None else ("--detach", commit)
    _git(root, "switch", "--quiet", *where)
