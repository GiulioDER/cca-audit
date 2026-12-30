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

from .config import TIMEOUT_S
from .toolpath import _is_inside, resolve_tool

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


def _run(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S, env=env)
    except (subprocess.TimeoutExpired, OSError):
        return None


def _git(where: str, *args: str) -> subprocess.CompletedProcess | None:
    exe = resolve_tool("git")
    if exe is None:
        return None
    return _run([exe, "-C", where, *args], {**os.environ, "LC_ALL": "C"})


def _ignored(top: str, path: str) -> bool:
    done = _git(top, "check-ignore", "-q", "--", path)
    return done is not None and done.returncode == 0


def _seen_by_git(top: str, directory: str) -> bool:
    """Whether a file cargo writes to `directory` can change the tree of the repository `top`."""
    real = [os.path.normcase(os.path.realpath(p)) for p in (directory, top)]
    if not _is_inside(*real):
        return False
    tracked = _git(top, "--literal-pathspecs", "ls-files", "-z", "--", directory)
    if tracked is None or tracked.returncode != 0 or tracked.stdout:
        return True
    return not all(_ignored(top, os.path.join(directory, name)) for name in _WRITTEN)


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
    top = _git(root, "rev-parse", "--show-toplevel")
    if top is None or (top.returncode != 0 and "not a git repository" not in top.stderr):
        return careful
    lock = os.path.join(root, "Cargo.lock")
    absent = not os.path.lexists(lock)
    if top.returncode != 0:
        return Workspace(own_directories=True, lock_flags=() if absent else ("--locked",))
    tree = top.stdout.rstrip("\n")
    written = (target, found.get("build_directory") or target)
    return Workspace(
        own_directories=not any(_seen_by_git(tree, directory) for directory in written),
        lock_flags=() if absent and _ignored(tree, lock) else ("--locked",),
    )
