"""Does a fix still work beside the other open ones?

A fix with a branch of its own does not hold the fixes whose pull requests are still open when it
starts (`fix_runs._base_of` says where that is), so two of them can conflict, or break each other
without a conflict. Before a fix's pull request opens, it is merged here with the default branch and
the open fixes and the tests run on the result, on a detached HEAD of the same checkout: a second
worktree would lack the project's installed dependencies.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from . import landing
from . import pipeline_state as ps
from .bugs.gitread import GitError, git
from .interpreter import pytest_env
from .toolpath import resolve_tool


@dataclass(frozen=True)
class Check:
    #: "clean", "conflict", "red", or "untested" (it merges, and the tests could not run).
    verdict: str
    #: The pull requests it does not work beside; none means the default branch itself.
    against: list[int] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    note: str = ""


#: The suffixes of a changelog written as text; the empty one is a bare `CHANGELOG`.
_PROSE = ("", ".md", ".markdown", ".rst", ".txt", ".adoc")


@contextlib.contextmanager
def kept_checkout(root):
    """Put the checkout back as it was, whatever happens inside. It must be clean on the way in,
    which is what makes it safe to throw away what a test run changed."""
    paths = landing.uncommitted(root)
    if paths:
        raise landing.LandingError(
            f"the working tree has uncommitted changes ({', '.join(paths[:5])}); commit them first")
    branch, commit = landing.current_branch(root), landing.head(root)
    try:
        yield
    finally:
        if landing._succeeds(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD"):
            landing._git(root, "merge", "--abort")
        landing.leave(root, branch, commit, discard=True)


def _is_changelog(path: str) -> bool:
    """A changelog in prose. Code of that name is not a list of entries, so it is not merged."""
    name = pathlib.PurePosixPath(path)
    return name.name.upper().startswith("CHANGELOG") and name.suffix.lower() in _PROSE


def _keep_both(top: str, path: str) -> bool:
    """Resolve a conflicted changelog with the lines of both sides; False when one deleted it."""
    ours, base, theirs = (
        done.stdout if done is not None and done.returncode == 0 else None
        for done in (ps._git(top, "show", f":{stage}:{path}") for stage in (2, 1, 3)))
    if ours is None or theirs is None:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        names = []
        for name, data in (("ours", ours), ("base", base or b""), ("theirs", theirs)):
            file = pathlib.Path(tmp) / name
            file.write_bytes(data)
            names.append(str(file))
        merged = ps._git(top, "merge-file", "--union", "-p", *names)
    if merged is None or merged.returncode != 0:
        return False
    (pathlib.Path(top) / path).write_bytes(merged.stdout)
    landing._git(top, "add", "--", path)
    return True


def merge(root, rev: str, *, throwaway: bool) -> list[str]:
    """Merge `rev` into what is checked out, keeping both sides of a changelog.

    Returns the files that conflict, with the merge aborted; none means it was committed. A
    `throwaway` merge is never seen by anyone, so it runs no commit hook and is not signed.
    """
    top = landing._git(root, "rev-parse", "--show-toplevel")
    quiet = ("--no-verify", "--no-gpg-sign") if throwaway else ()
    try:
        git(pathlib.Path(top), "merge", "--no-ff", "--no-edit", *quiet, rev)
        return []
    except GitError as exc:
        listed = landing._git(top, "diff", "--name-only", "--diff-filter=U", "-z")
        files = [f for f in listed.split("\0") if f]
        if not files:
            raise landing.LandingError(str(exc)) from exc
    left = [f for f in files if not (_is_changelog(f) and _keep_both(top, f))]
    if left:
        landing._git(top, "merge", "--abort")
        return left
    landing._git(top, "commit", "--quiet", "--no-edit", *quiet)
    return []


def tip(root, entry: dict) -> str:
    """What a fix is now: its branch, or its commit once the branch is gone."""
    ref = f"refs/heads/{entry['branch']}"
    known = entry["branch"] and landing._succeeds(root, "rev-parse", "--verify", "--quiet", ref)
    return ref if known else entry["commit"]


def _join(root, base: str, entries: list[dict]) -> tuple[list[dict], dict[int, list[str]]]:
    """Check out `base` with each of `entries` merged in turn: those that merged, and the
    conflicting files of each that did not, by pull request."""
    landing._git(root, "switch", "--quiet", "--detach", base)
    joined, refused = [], {}
    for entry in entries:
        files = merge(root, tip(root, entry), throwaway=True)
        if files:
            refused[entry["pr"]] = files
        else:
            joined.append(entry)
    return joined, refused


def _conflicts(root, base: str, entry: dict, others: list[dict]) -> tuple[list[int], list[str]]:
    """Which of `others` the fix conflicts with, one at a time; none means `base` itself."""
    _, refused = _join(root, base, [entry])
    if refused:
        return [], next(iter(refused.values()))
    against, files = [], []
    for other in others:
        _join(root, base, [other])
        found = merge(root, tip(root, entry), throwaway=True)
        if found:
            against.append(other["pr"])
            files += [f for f in found if f not in files]
    return against or [o["pr"] for o in others], files


def _program(root, name: str) -> str | None:
    """The executable of a stored test command. One named by a path is the project's own."""
    if os.path.dirname(name):
        return shutil.which(str(pathlib.Path(root) / name))
    return resolve_tool(name, str(root))


def _run(root, commands: list[list[str]], timeout: int) -> tuple[str, str]:
    """("clean" | "red" | "untested", why). A red command counts even when another cannot run."""
    if not commands:
        return "untested", "no test command is stored for it"
    untested = ""
    for words in commands:
        shown = " ".join(words)
        exe = _program(root, words[0])
        if exe is None:
            untested = f"`{shown}` did not run: {words[0]} was not found"
            continue
        try:
            done = subprocess.run([exe, *words[1:]], cwd=root, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=timeout, check=False, env=pytest_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            untested = f"`{shown}` did not run to its end: {exc.__class__.__name__}"
            continue
        if done.returncode != 0:
            said = done.stdout.decode("utf-8", "replace").strip().splitlines()
            return "red", f"`{shown}` exited {done.returncode}: {said[-1] if said else 'no output'}"
    return ("untested", untested) if untested else ("clean", "")


def _commands(entries: list[dict]) -> list[list[str]]:
    distinct: list[list[str]] = []
    for entry in entries:
        distinct += [c for c in entry["test_cmds"] if c not in distinct]
    return distinct


def try_merge(root, entry: dict, others: list[dict], base: str, *, untested: str = "",
               timeout: int = 600) -> Check:
    """Merge the fix `entry` with `base` and the open fixes `others`, and run their tests.

    An open fix that does not merge itself is left out and named in the note: that is its own pull
    request's conflict. `untested` says why the tests cannot run here, and then none is tried.
    """
    with kept_checkout(root):
        joined, refused = _join(root, base, others)
        aside = "".join(f"; left out #{pr}, which conflicts in {', '.join(files)}"
                        for pr, files in refused.items())
        if merge(root, tip(root, entry), throwaway=True):
            against, files = _conflicts(root, base, entry, joined)
            return Check("conflict", against, files, f"conflicts in {', '.join(files)}{aside}")
        if untested:
            return Check("untested", note=f"the combined tests did not run: {untested}{aside}")
        verdict, note = _run(root, _commands([*joined, entry]), timeout)
        if verdict != "red":
            said = f"the combined tests did not run: {note}" if note else "merged and tested"
            return Check(verdict, note=said + aside)
        against = [e["pr"] for e in joined]
        if joined:
            _join(root, base, [entry])
            alone, alone_note = _run(root, _commands([entry]), timeout)
            if alone == "red":
                against, note = [], alone_note
        return Check("red", against, note=note + aside)


def merge_default(root, branch: str, base: str) -> list[str]:
    """Merge `base` into `branch` for good. Returns the files that conflict, the branch then
    left alone."""
    with kept_checkout(root):
        landing._git(root, "switch", "--quiet", branch)
        return merge(root, base, throwaway=False)
