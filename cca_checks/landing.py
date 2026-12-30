"""Where a fix lands: on a branch and pull request of its own, or as a commit on the audited branch.

The git and GitHub half of the fix queue (`fix_queue.py` holds the file and its rules). It creates
and switches local branches and asks GitHub questions through `gh`; it never pushes and never opens
a pull request, which the client does itself, in view of its own permission rules.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple

from .bugs.github import GhError, Runner, gh
from .bugs.gitread import GitError, default_ref, git, remote_repo, trusted_git

#: The default branch of a clone with no remote one.
_LOCAL_DEFAULTS = ("refs/heads/main", "refs/heads/master")
_ORIGIN = "refs/remotes/origin/"
#: For everything one `fetch` asks of origin. The clients cut a shell command off after two minutes.
FETCH_LIMIT_S = 60
#: Hashes in one command: where git is a batch file, Windows allows a command line 8,191 characters.
_VALUES_AT_ONCE = 150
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
    #: The commit that was checked out. The P3 commit of a deferred run starts from it.
    #: `fix_runs._base_of` says when a queued fix does.
    base: str
    #: The branch that was checked out; None on a detached HEAD.
    start_branch: str | None
    #: Nothing is pushed: `no-pr`, no GitHub remote, no `gh`, or no write permission.
    local_only: bool


class Fetched(NamedTuple):
    #: Why origin could not be fetched; empty when it was, or when there is none.
    note: str
    #: Origin answered, and named no default branch or one this clone does not have. What this clone
    #: still holds then says nothing about what a push would publish.
    no_default: bool = False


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


def _shell_safe(branch: str, why: str) -> str:
    if not _SHELL_SAFE.fullmatch(branch):
        raise LandingError(
            f"branch {branch!r} cannot be used in a shell command as it is, and {why}")
    return branch


def default_branch(root) -> str:
    """The short name of the default branch, as a pull request names it."""
    ref = _default(root)
    if ref is None:
        raise LandingError("this clone has no default branch")
    return _shell_safe(
        re.sub(r"^refs/(heads|remotes/[^/]+)/", "", ref),
        "the command that opens the pull request names it as the default branch; rename it on "
        "origin and run the refused command again, or publish nothing with `python -m cca_checks "
        "pipeline queue refresh --no-pr`, which does it for every queue that was not stopped")


def default_tip(root) -> str | None:
    ref = _default(root)
    return _git(root, "rev-parse", ref) if ref else None


def is_origins_default(root, branch: str | None) -> bool:
    return branch is not None and _default(root) == f"{_ORIGIN}{branch}"


def knows_origins_default(root) -> bool:
    """Whether this clone has a ref to take for origin's default branch. Without a usable
    `origin/HEAD` that is `origin/master`, or else `origin/main`, so it may be a guess."""
    return default_ref(pathlib.Path(root)) is not None


def once_held(root, commit: str, since: str = "") -> bool:
    """Whether the default branch, as this clone knew it at `since` or later, held `commit`; at any
    time when `since` is empty.

    Git's log of the ref is the evidence, so False also means that there is no such log.
    """
    ref = _default(root)
    if ref is None:
        return False
    # A second early: the log counts in seconds, and the ref may have moved within that one.
    start = datetime.fromisoformat((since or "2000-01-01T00:00:00Z").replace("Z", "+00:00")) \
        - timedelta(seconds=1)
    try:
        # Without the option, a signed commit adds lines of its own where log.showSignature is set.
        log = _git(root, "log", "--walk-reflogs", "--no-show-signature", "--date=unix",
                   "--format=%H %gd", ref).splitlines()
    except LandingError:
        return False
    values = [line.split()[0] for line in log if int(line.rsplit("{", 1)[1].rstrip("}"))
              >= start.timestamp()]
    with contextlib.suppress(LandingError):
        values.append(_git(root, "rev-parse", "--verify", "--quiet",
                           f"{ref}@{{{start.isoformat()}}}"))
    for at in range(0, len(values), _VALUES_AT_ONCE):
        group = values[at:at + _VALUES_AT_ONCE]
        try:
            # The merge base with several commits is the one with a merge of them all: `commit`
            # itself when one of them holds it.
            if _git(root, "merge-base", commit, *group) == commit:
                return True
        except LandingError:
            # No commit in common, or git has lost one of them or of their history.
            if any(is_ancestor(root, commit, value) for value in group):
                return True
    return False


def _end_tree(proc: subprocess.Popen) -> None:
    """End git and the helpers it started. On Windows `git` may be a wrapper whose child would go
    on fetching."""
    if sys.platform == "win32":
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                                "taskkill.exe")
        with contextlib.suppress(OSError):
            subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def _ask_origin(root, deadline: float, *args: str) -> str:
    """Run a git command that talks to origin; its output. Git does not ask for a username or
    password on the terminal. A command still running at `deadline` is ended; its output goes to
    files rather than pipes, because a helper that outlives git keeps a pipe open."""
    try:
        exe = trusted_git(pathlib.Path(root))
    except GitError as exc:
        raise LandingError(str(exc)) from exc
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen([exe, "-C", str(root), *args], stdin=subprocess.DEVNULL,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                     "GCM_INTERACTIVE": "never"},
                                stdout=out, stderr=err, start_new_session=True)
        try:
            code = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            _end_tree(proc)
            raise LandingError(f"it did not answer within {FETCH_LIMIT_S} s") from exc
        except BaseException:
            _end_tree(proc)
            raise
        said = err if code else out
        said.seek(0)
        text = said.read().decode("utf-8", "replace").strip()
    if code:
        raise LandingError(f"git {args[0]} failed: {text}")
    return text


def _fetch_branch(root, name: str, deadline: float) -> None:
    """Fetch one branch of origin, also in a clone set up to fetch only another one."""
    _ask_origin(root, deadline, "fetch", "--quiet", "origin",
                f"+refs/heads/{name}:{_ORIGIN}{name}")


def _known_name(root) -> str | None:
    """The branch `origin/HEAD` names; None when it is missing or names one that is not here."""
    try:
        ref = _git(root, "symbolic-ref", "--quiet", f"{_ORIGIN}HEAD")
    except LandingError:
        return None
    known = ref.startswith(_ORIGIN) and _succeeds(root, "rev-parse", "--verify", "--quiet", ref)
    return ref.removeprefix(_ORIGIN) if known else None


def _fetch_default(root, deadline: float) -> bool:
    """Fetch the branch origin names as its default one or, when it names none, the one this clone
    knows; False when neither is there to fetch, or when the one origin names could not be fetched
    and is not in this clone."""
    heads = [left.removeprefix("ref: refs/heads/") for left, _, name in (
        line.partition("\t") for line in _ask_origin(
            root, deadline, "ls-remote", "--symref", "origin", "HEAD").splitlines())
        if name == "HEAD" and left.startswith("ref: refs/heads/")]
    if heads:
        name, failed = heads[0], None
        try:
            _fetch_branch(root, name, deadline)
        except LandingError as exc:
            failed = exc
        if not _succeeds(root, "rev-parse", "--verify", "--quiet", f"{_ORIGIN}{name}"):
            return False
        # Origin has answered, so a failed fetch does not leave the old name in place.
        if _known_name(root) != name:
            _git(root, "symbolic-ref", f"{_ORIGIN}HEAD", f"{_ORIGIN}{name}")
        if failed is not None:
            raise failed
        return True
    known = _known_name(root)  # an empty origin, or one whose HEAD names no branch
    if known is not None:
        with contextlib.suppress(LandingError):
            _fetch_branch(root, known, deadline)
            return True
    return False


def _last_known(exc: LandingError) -> str:
    return f"origin could not be fetched, so its last known state was used ({exc})"


def fetch(root) -> Fetched:
    """Ask origin which branch is its default one, and bring that up to date. A failure is returned
    as a note: the caller then works with the last known state. Without an origin there is nothing
    to fetch."""
    if not _succeeds(root, "remote", "get-url", "origin"):
        return Fetched("")
    deadline, no_default = time.monotonic() + FETCH_LIMIT_S, False
    try:
        no_default = not _fetch_default(root, deadline)
        if no_default:
            _ask_origin(root, deadline, "fetch", "--quiet", "origin")
    except LandingError as exc:
        return Fetched(_last_known(exc), no_default)
    return Fetched("", no_default)


def fetch_tip(root, name: str) -> tuple[str, str]:
    """The tip of origin's branch `name`, and a note when it could not be fetched and the last one
    known here is given. Refused when this clone has none; a local branch is never used."""
    ref, note = f"{_ORIGIN}{name}", ""
    try:
        _fetch_branch(root, name, time.monotonic() + FETCH_LIMIT_S)
    except LandingError as exc:
        if not _succeeds(root, "rev-parse", "--verify", "--quiet", ref):
            raise LandingError(f"origin's branch {name} could not be fetched, and this clone does "
                               f"not have it ({exc})") from exc
        note = _last_known(exc)
    return _git(root, "rev-parse", ref), note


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
        _shell_safe(branch, "the commands that switch to it and push it name it; rename it, or "
                            "work on a branch with a plain name, and start again")
    local_only = no_pr or not _may_push(root, run or gh)
    if default is None or is_ancestor(root, base, default):
        return Landing("pr", base, branch, local_only)
    if branch is None:
        raise LandingError(
            "HEAD is detached at a commit that is not on the default branch, so the fixes have no "
            "branch to land on; create one with `git switch -c <name>` and start again")
    if is_origins_default(root, branch):
        raise LandingError(
            f"{branch} is the default branch and holds commits that origin's does not, which every "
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

    An existing branch is left as it is, whatever it holds, and this try gets the next free name:
    it may hold an earlier try's commit, which the next fixer reads, or be in use by another
    worktree.
    """
    stem = name = branch_name(root, run_id, finding)
    attempt = 1
    while _succeeds(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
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
