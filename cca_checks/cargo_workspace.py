"""Where a cargo build writes, and how a check keeps that out of the project under audit.

In a fix or deferred run the gate refuses a tree that changed before the plan. In a project, cargo
itself writes the target directory, the build directory, and `Cargo.lock` when it is missing or out
of date. The first two can be moved. Restoring the lock file afterwards could lose somebody else's
edit, so cargo may only create it where the gate cannot see it. What the project's tests and build
scripts write is not controlled.
"""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import TIMEOUT_S
from .toolpath import resolve_tool

#: What cargo prints when `--locked` stops it from writing the lock file.
LOCK_REFUSED = "--locked was passed to prevent this"

#: What cargo puts at the top of a target or build directory: a project may ignore some of it only.
_WRITTEN = ("debug/any", "tmp/any", "CACHEDIR.TAG", ".rustc_info.json")


@dataclass(frozen=True)
class Workspace:
    """What a check may leave to cargo's defaults in one workspace."""

    #: The gate sees neither the target nor the build directory.
    own_directories: bool
    #: `--locked`, or nothing when the gate cannot see the lock file cargo would create.
    lock_flags: tuple[str, ...]


def isolated(directory: str) -> dict[str, str]:
    """The environment that puts cargo's target and build directories in `directory`.

    Variables and not `--config`, which a cargo older than 1.63 refuses.
    """
    return {**os.environ, "CARGO_TARGET_DIR": directory, "CARGO_BUILD_BUILD_DIR": directory}


def _run(cmd: list[str], env: dict[str, str] | None = None,
         stdin: str | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S, env=env, input=stdin)
    except (subprocess.TimeoutExpired, OSError):
        return None


def _git(where: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess | None:
    exe = resolve_tool("git")
    if exe is None:
        return None
    return _run([exe, "-C", where, *args], {**os.environ, "LC_ALL": "C"}, stdin)


def _ignored(top: str, *paths: str) -> bool:
    """Whether git ignores all of `paths`. It exits with 0 for any one, and prints the ignored."""
    done = _git(top, "check-ignore", "--stdin", "-z", stdin="\0".join(paths))
    return done is not None and done.returncode == 0 and done.stdout.split("\0")[:-1] == list(paths)


def _repository(directory: str) -> str | None:
    """The top of the repository that holds `directory`, "" for proven none, None when unknown.

    Git says "not a git repository" also when a setting or a broken `.git` file stopped its search.
    """
    real = Path(os.path.realpath(directory))
    around = (real, *real.parents)
    done = _git(str(next(filter(os.path.isdir, around), real)), "rev-parse", "--show-toplevel")
    if done is None or "GIT_DIR" in os.environ:
        return None
    if done.returncode == 0:
        return done.stdout.rstrip("\n")
    entry = any(os.path.lexists(above / ".git") for above in around)
    return "" if "not a git repository" in done.stderr and not entry else None


def _seen_by_git(directory: str) -> bool:
    """Whether a file cargo writes to `directory` changes the tree of the repository around it."""
    directory = os.path.realpath(directory)
    top = _repository(directory)
    if not top:
        return top is None
    tracked = _git(top, "--literal-pathspecs", "ls-files", "-z", "--", directory)
    if tracked is None or tracked.returncode != 0 or tracked.stdout:
        return True
    return not _ignored(top, *(os.path.join(directory, name) for name in _WRITTEN))


def inspect(cargo: str, manifest: str) -> Workspace:
    """How to build the workspace of `manifest`. What cannot be found out counts as seen."""
    careful = Workspace(own_directories=False, lock_flags=("--locked",))
    done = _run([cargo, "metadata", "--no-deps", "--format-version", "1",
                 "--manifest-path", manifest])
    if done is None or done.returncode != 0:
        return careful
    try:
        found = json.loads(done.stdout)
        root, target = found["workspace_root"], found["target_directory"]
    except (ValueError, KeyError):
        return careful
    tree = _repository(root)
    if tree is None:
        return careful
    lock = os.path.join(root, "Cargo.lock")
    unseen = not os.path.lexists(lock) and (not tree or _ignored(tree, lock))
    written = {target, found.get("build_directory") or target}
    return Workspace(
        own_directories=not any(_seen_by_git(directory) for directory in written),
        lock_flags=() if unseen else ("--locked",),
    )
