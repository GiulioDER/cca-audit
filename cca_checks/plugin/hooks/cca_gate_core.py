#!/usr/bin/env python
"""The rules of the CCA commit and stop gates, in one stdlib-only module.

WHY ONE MODULE. 0.10.x kept the required-layer table twice, once in
`cca_checks/pipeline_state.py` and once in the standalone commit guard, pinned by
a drift test. A second hook would have made it three copies. Instead the hooks
and `pipeline_state` all load this file by path from their own directory, so the
rules exist once and the hooks still import nothing outside the stdlib.

WHAT CHANGED FROM 0.10.x, and why each change exists:
  * fixes are detected from the TREE, not from `fixes_applied`. In 0.10.x an
    agent that edited code and never recorded L4 left `fixes_applied == 0`, and
    the guard stopped requiring L5, L5.5 and L5.6.
  * every layer, L0.4 to L6, is required when its condition holds.
  * order is checked by a monotonic `seq`, and every verdict from L5 onward
    carries the fingerprint it judged, so an edit after a verdict makes it stale.
  * only `done` satisfies a required layer; 0.10.x let `--status n/a` pass.
  * L2.6, L5.4 and L5.6 must be recorded by their tools.

A run whose state lacks `"schema": 2` was started by 0.10.x and is judged by the
0.10.x rules, verbatim (`legacy_commit_reasons`).

THE BOUND, stated as 0.10.x stated it: an agent with a shell can write the state
file. These rules make forgetting a layer impossible and forging one a
deliberate act. They do not prove a layer was performed well.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone

SCHEMA = 2
LAYERS = ("L0.4", "L1", "L2", "L2.5", "L2.6", "L3", "L4", "L5", "L5.4", "L5.5", "L5.6", "L6")
TIERS = ("FAST", "STANDARD", "DEEP", "LITE")
#: The tiers with no disposition ledger (Step 2.5b), no L2.6 scorecard and no L5.5 review.
#: LITE is the single agent tier (`/cca-lite`): its L2.5 verdicts are re-settled by the tools
#: at record time instead of by fp-check, and the tool layers L5.4 and L5.6 stand in for L6.
LIGHT_TIERS = ("FAST", "LITE")
MODES = ("DIFF", "HUNT", "DEFERRED", "FIX")
APPROVING_VERDICT = "APPROVED"
#: The command that records each tool layer. The package's own copy of each tool, so a
#: stale `.claude/tools/` from an older install can never be the one that runs.
TOOL_LAYERS = {
    "L2.6": "python -m cca_checks scorecard --json --record",
    "L5.4": "python -m cca_checks fixaudit record",
    "L5.6": "python -m cca_checks tautology verify --proof ... --record",
}
FIX_VERDICT_LAYERS = ("L5", "L5.4", "L5.5", "L5.6", "L6")
HEADINGS = {
    "L0.4": "Step 0.4", "L1": "Step 1", "L2": "Step 2", "L2.5": "Step 2.5",
    "L2.6": "Step 2.6", "L3": "Step 3", "L4": "Step 4", "L5": "Step 5",
    "L5.4": "Step 5.4", "L5.5": "Step 5.5", "L5.6": "Step 5.6", "L6": "Step 6",
}
STOP_REFUSAL_CAP = 3
#: Layers whose work is written to disk at record time, and what the file holds. A run
#: paused after one of them resumes from these files instead of from a lost context.
OUTPUT_LAYERS = {
    "L1": "the auditors' findings arrays, as returned (one JSON array per auditor, "
          "or one combined array)",
    "L2": "the consolidated unique findings",
    "L2.5": "the verdict for every consolidated finding",
    "L3": "the fix plan (finding ids to fix, deferred ids)",
    "L4": "the fixes applied (fix id, finding id, files)",
}
PAUSED_REASON = "the run is paused; resume it, finish it, or abort it"
EXCLUDED = ".claude/audits"
#: Bound on the whole fingerprint. The hook timeouts in the settings snippet sit
#: above it: a hook that times out is a non-blocking error, which fails OPEN.
FINGERPRINT_TIMEOUT_S = 30

# 0.10.x tables, verbatim, for runs that started under them.
LEGACY_CORE_REQUIRED = ("L1", "L2", "L2.5", "L6")
LEGACY_FIX_REQUIRED = {
    "FAST": ("L5",),
    "STANDARD": ("L5", "L5.5", "L5.6"),
    "DEEP": ("L5", "L5.5", "L5.6"),
}
LEGACY_BAD_STATUS = frozenset({"skipped", "failed"})

_NO_FIX_REASON = (
    "this run was started with `no-fix`, which forbids editing and committing; "
    "abort the run first if this commit is unrelated"
)


# --- state IO ------------------------------------------------------------------

def state_file(root) -> pathlib.Path:
    return pathlib.Path(root) / ".claude" / "audits" / "run-state.json"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_state(root) -> dict | None:
    path = state_file(root)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"run state at {path} is unreadable ({exc.__class__.__name__})"
        ) from exc
    if not isinstance(raw, dict):
        raise ValueError(f"run state at {path} is not a JSON object")
    return raw


def write_state(root, state: dict) -> None:
    write_json(state_file(root), state)


def write_json(path: pathlib.Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# --- open run registry -----------------------------------------------------------
#
# WHY IT EXISTS. Both hooks used to find the run from the session's directory. A run
# opened in a worktree below it (`.claude/worktrees/<x>`) was invisible to them: the
# Stop hook never blocked, and the commit guard let `cd <worktree> && git commit`
# through. `pipeline start` now writes the run's root here and `close` and `abort`
# remove it, so a hook can find a run below the directory it was started in.
#
# It is a LOOKUP AID, never a gate by itself: every caller swallows a failure here
# with a warning, and an entry whose run-state.json is gone is simply skipped.

REGISTRY_ENV = "CCA_RUN_REGISTRY"


def registry_path() -> pathlib.Path:
    """`$CCA_RUN_REGISTRY` when set, else `~/.claude/cca/open-runs.json`."""
    configured = os.environ.get(REGISTRY_ENV)
    if configured:
        return pathlib.Path(configured)
    return pathlib.Path.home() / ".claude" / "cca" / "open-runs.json"


def _read_registry(path: pathlib.Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    raw = json.loads(text)
    runs = raw.get("runs") if isinstance(raw, dict) else None
    if not isinstance(runs, dict):
        raise ValueError(f"the run registry at {path} is not a {{\"runs\": {{...}}}} object")
    return runs


def _write_registry(path: pathlib.Path, runs: dict) -> None:
    """Write then `os.replace`, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".open-runs.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"runs": runs}, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _same_root(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def register(root, run_id: str) -> None:
    """Record that a run is open at `root` (stored as its realpath)."""
    path = registry_path()
    key = os.path.realpath(root)
    runs = {k: v for k, v in _read_registry(path).items() if not _same_root(k, key)}
    runs[key] = {"run_id": run_id, "registered_utc": now()}
    _write_registry(path, runs)


def unregister(root) -> None:
    """Forget the run at `root`. No registry, or no entry, is not an error."""
    path = registry_path()
    key = os.path.realpath(root)
    runs = _read_registry(path)
    kept = {k: v for k, v in runs.items() if not _same_root(k, key)}
    if len(kept) != len(runs):
        _write_registry(path, kept)


def open_queue(root) -> tuple[pathlib.Path, dict] | None:
    """The fix queue at `root` that still has a finding to fix, with its file; None without one.

    `cca_checks.fix_queue` owns the file and its rules. A paused or stopped queue holds nobody,
    and neither does one that cannot be read: the package refuses to work with that one.
    """
    for file in sorted((state_file(root).parent / "runs").glob("*/queue.json")):
        try:
            queue = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(queue, dict) or queue.get("stopped") or queue.get("paused"):
            continue
        entries = queue.get("entries")
        if isinstance(entries, list) and any(
                isinstance(e, dict) and e.get("status") in ("pending", "fixing") for e in entries):
            return file, queue
    return None


def registered_queue_roots() -> list[pathlib.Path]:
    """Every registered root with no open run and a fix queue still to finish, sorted."""
    return [pathlib.Path(key) for key in sorted(_read_registry(registry_path()))
            if not state_file(key).exists() and open_queue(key) is not None]


def registered_roots() -> list[pathlib.Path]:
    """Every registered root whose run-state.json still exists, sorted."""
    roots = []
    for key in sorted(_read_registry(registry_path())):
        if state_file(key).exists():
            roots.append(pathlib.Path(key))
    return roots


def append_log(root, line: str) -> pathlib.Path:
    log = state_file(root).parent / "EXECUTION_LOG.md"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(line if line.endswith("\n") else line + "\n")
    return log


# --- fingerprint -----------------------------------------------------------------

def _inside(path: str, root: str) -> bool:
    """True when `path` is `root` or lies anywhere under it (symlinks resolved)."""
    real_root = os.path.realpath(root)
    try:
        return os.path.commonpath([os.path.realpath(path), real_root]) == real_root
    except ValueError:  # different drives: certainly not inside
        return False


def _git_exe(root: str) -> str | None:
    """The git to run, or None when the only candidate cannot be trusted.

    `root` is the repository top level, i.e. the tree under audit. A git found
    anywhere inside it is refused, not only one at its root: on Windows
    `shutil.which` still prepends the current directory unless
    NoDefaultCurrentDirectoryInExePath is set, and the hook's cwd may be any
    subdirectory of the repository, whose contents the audited code controls.
    """
    # Explicit PATH: without it Windows searches the current directory first, and
    # the current directory is the repository under audit (see cca_checks/toolpath.py).
    found = shutil.which("git", path=os.environ.get("PATH"))
    if not found or not os.path.isabs(found):
        return None
    exe = os.path.abspath(found)
    if _inside(os.path.dirname(exe), root):
        return None
    return exe


def _top_hint(root: str) -> str:
    """Nearest ancestor holding `.git`, found without running git; else `root` itself."""
    for candidate in [pathlib.Path(root), *pathlib.Path(root).parents]:
        if (candidate / ".git").exists():
            return str(candidate)
    return root


def fingerprint(root) -> str | None:
    """Tree id of the working tree content, or None when it cannot be computed.

    A tree id rather than a hash of `git diff HEAD`, so the value survives the
    commit at Step 7: committing the same content moves HEAD but not the tree.
    Built in a COPY of the index so the user's staging area is never touched, and
    the run's own `.claude/audits` is removed from that copy so its state, log and
    ledger cannot perturb it, whatever the repository's ignore rules say.

    The tree covers the WHOLE repository even when `root` is a subdirectory, so an
    edit elsewhere is seen. FINGERPRINT_TIMEOUT_S is one deadline for everything
    here: each git call gets what is left of it, and past it there is no answer.
    """
    return _fingerprint(root, staged=False)[0]


def commit_view(root) -> tuple[str | None, bool | None]:
    """(fingerprint, staged_ok) under ONE deadline, for the commit guard.

    `git commit` ships the INDEX, while the verdicts judged the WORKING TREE. Content
    staged and then changed again in the working tree would be committed while every
    verdict read fresh. `staged_ok` is True when every staged path (index differing
    from HEAD, outside the run's `.claude/audits`) holds exactly its working tree
    content, False when one does not, None when it cannot be told. Staging only some
    of the judged files stays allowed: each staged file is content a verdict saw.
    """
    return _fingerprint(root, staged=True)


def _fingerprint(root, *, staged: bool) -> tuple[str | None, bool | None]:
    root = str(pathlib.Path(root).resolve())
    # Checked against the nearest `.git` ancestor BEFORE any execution, and again
    # against git's own answer below.
    git = _git_exe(_top_hint(root))
    if git is None:
        return None, None
    deadline = time.monotonic() + FINGERPRINT_TIMEOUT_S

    def run(*args, top=None, env=None, raw=False) -> str:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired([git, *args], FINGERPRINT_TIMEOUT_S)
        out = subprocess.run(
            [git, "-C", top or root, *args], capture_output=True, check=True,
            timeout=max(0.1, remaining), env=env,
        ).stdout.decode("utf-8", "replace")
        # raw: a `-z` path list, where stripping would eat a leading space of a path.
        return out if raw else out.strip()

    def paths(*args, top, env) -> set[str]:
        return {p for p in run(*args, top=top, env=env, raw=True).split("\0") if p}

    try:
        top = os.path.realpath(run("rev-parse", "--show-toplevel"))
        if _git_exe(top) is None:
            return None, None
        rel = os.path.relpath(os.path.realpath(root), top).replace(os.sep, "/")
        if rel == ".." or rel.startswith("../"):
            return None, None
        # `:(literal)`: a run directory named with glob characters is not a pattern.
        audits = EXCLUDED if rel == "." else f"{rel}/{EXCLUDED}"
        excluded = ":(literal)" + audits
        index = run("rev-parse", "--path-format=absolute", "--git-path", "index", top=top)
        with tempfile.TemporaryDirectory(prefix="cca-fp-") as tmp:
            tmp_index = os.path.join(tmp, "index")
            if os.path.exists(index):
                # copy2, not copyfile: the copy must keep the real index's mtime. A
                # copy stamped "now" defeats git's racy-clean check, and an edit made
                # in the same filesystem tick as the last index write was then missed
                # (about 1 in 4 on a loaded Windows machine, measured 2026-10-10).
                shutil.copy2(index, tmp_index)
            env = {**os.environ, "GIT_INDEX_FILE": tmp_index}
            staged_ok = None
            if staged:
                # Read from the copy BEFORE `add -A` rewrites it. A diff pathspec may
                # exclude an ignored path (only `git add` refuses that). --no-renames:
                # rename pairing is never used here and is quadratic inside the deadline,
                # and without it a rename lists its source as a deletion.
                scope = ("--", ".", f":(exclude,literal){audits}")
                names = ("--no-renames", "--name-only", "-z")
                cached = paths("diff", "--cached", *names, *scope, top=top, env=env)
                dirty = paths("diff", *names, *scope, top=top, env=env)
                # A staged deletion of a file still on disk is untracked to the index, so
                # it is in no `dirty` list; yet the commit drops a file the verdicts saw.
                gone = paths("diff", "--cached", "--diff-filter=D", *names, *scope,
                             top=top, env=env)
                staged_ok = not (cached & dirty) and not any(
                    os.path.lexists(os.path.join(top, p)) for p in gone
                )
            run("add", "-A", "--", ".", top=top, env=env)
            # Dropped from the index afterwards rather than excluded by pathspec: an
            # exclude pathspec naming an ignored path makes `git add` exit 1, and
            # which paths are ignored depends on the user's .gitignore, so only
            # removal is independent of every ignore rule.
            run("rm", "--cached", "-r", "-q", "--ignore-unmatch", "--", excluded,
                top=top, env=env)
            return run("write-tree", top=top, env=env) or None, staged_ok
    except (OSError, ValueError, subprocess.SubprocessError):
        # ValueError: os.path.relpath across drives. Fail closed (fixes become owed).
        return None, None


# --- rules -----------------------------------------------------------------------

def is_legacy(state: dict) -> bool:
    return state.get("schema") != SCHEMA


def _std(state: dict) -> bool:
    return str(state.get("tier", "")).upper() not in LIGHT_TIERS


def _lite(state: dict) -> bool:
    return str(state.get("tier", "")).upper() == "LITE"


def _hunt(state: dict) -> bool:
    return str(state.get("mode", "DIFF")).upper() == "HUNT"


def _judges_cells(state: dict) -> bool:
    """Whether L2.6 is owed: the scorecard judges an audit once, not each fix run of it."""
    return _std(state) and str(state.get("mode", "DIFF")).upper() != "FIX"


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def fixes_owed(state: dict, tree: str | None) -> bool:
    """True when L4 onward is owed. Unknown fingerprints count as changed.

    An L3 that planned fixes owes them before the tree changes too: otherwise L6 could
    follow L3 directly and the run close COMPLETE with its planned fixes never applied.
    """
    base = state.get("base_tree")
    return (
        _int(state.get("fixes_applied")) > 0 or tree is None or base is None or tree != base
        or _fixes_planned(state)
    )


def required_layers(state: dict, owed: bool) -> tuple[str, ...]:
    if state.get("ended"):
        return ()
    req: list[str] = []
    if _hunt(state):
        req.append("L0.4")
    req += ["L1", "L2", "L2.5"]
    if _judges_cells(state):
        req.append("L2.6")
    if not state.get("no_fix"):
        req.append("L3")
        if owed:
            req += ["L4", "L5"]
            if state.get("fix_audit"):
                req.append("L5.4")
            if _std(state):
                req += ["L5.5", "L5.6"]
            elif _lite(state):
                req.append("L5.6")
        if not _lite(state):
            req.append("L6")
    return tuple(req)


def predecessors(layer: str, state: dict, owed: bool) -> tuple[str, ...]:
    std = _std(state)
    audited = bool(state.get("fix_audit"))
    if layer == "L6":
        if owed:
            tail = ("L5", "L5.4") if audited else ("L5",)
            return tail + ("L5.5", "L5.6") if std else tail
        return ("L3",)
    table = {
        "L0.4": (),
        "L1": ("L0.4",) if _hunt(state) else (),
        "L2": ("L1",),
        "L2.5": ("L2",),
        "L2.6": ("L2.5",),
        "L3": ("L2.5", "L2.6") if _judges_cells(state) else ("L2.5",),
        "L4": ("L3",),
        "L5": ("L4",),
        "L5.4": ("L5",),
        "L5.5": ("L5.4",) if audited else ("L5",),
        "L5.6": ("L5.4",) if audited else ("L5",),
    }
    return table[layer]


def _layers(state: dict) -> dict:
    raw_layers = state.get("layers")
    layers: dict = raw_layers if isinstance(raw_layers, dict) else {}
    return layers


def _layer_reasons(layer: str, state: dict, owed: bool, tree: str | None) -> list[str]:
    """Why one required layer is not satisfied. Empty means satisfied.

    The one per layer check: `outstanding` and `next_owed` both read it, so "complete"
    and "what to do next" cannot disagree about a layer.
    """
    layers = _layers(state)
    entry = layers.get(layer)
    where = HEADINGS[layer]
    if not isinstance(entry, dict):
        return [f"{layer} has no recorded verdict (re-read {where})"]
    reasons: list[str] = []
    status = str(entry.get("status", "")).lower()
    if status != "done":
        reasons.append(
            f"{layer} is recorded as {status or 'empty'}; a required layer must be "
            f"done (re-read {where})"
        )
    else:
        if layer in TOOL_LAYERS and entry.get("source") != "tool":
            reasons.append(f"{layer} must be recorded by its tool: {TOOL_LAYERS[layer]}")
        if layer in FIX_VERDICT_LAYERS and owed and (tree is None or entry.get("tree") is None):
            # Unknown is never current: None == None would read every verdict as fresh.
            reasons.append(
                f"{layer} cannot be shown current: the working tree could not be "
                "fingerprinted (git missing from PATH, older than 2.31, or timed out)"
            )
        elif layer in FIX_VERDICT_LAYERS and owed and entry.get("tree") != tree:
            reasons.append(
                f"{layer} was recorded before the latest edit to the tree; run it again "
                f"(re-read {where})"
            )
        for prior in predecessors(layer, state, owed):
            before = layers.get(prior)
            if isinstance(before, dict) and _int(before.get("seq")) >= _int(entry.get("seq")):
                reasons.append(
                    f"{layer} is older than {prior}, which was recorded again after it; "
                    f"run {layer} again (re-read {where})"
                )
    if layer == "L0.4" and str(entry.get("detail", "")).strip().upper() != "PASS":
        reasons.append(
            "L0.4 did not read PASS; a hunt that fails viability must be aborted, not continued"
        )
    if layer == "L6":
        verdict = str(entry.get("detail", "")).strip().upper()
        if not verdict:
            reasons.append(
                "L6 was recorded without a verdict; record it as "
                "--detail APPROVED, REVISE or BLOCKED"
            )
        elif verdict != APPROVING_VERDICT:
            reasons.append(
                f"the L6 architect gate returned {verdict}, not {APPROVING_VERDICT}"
            )
    return reasons


def outstanding(state: dict, tree: str | None) -> list[str]:
    """Why this schema 2 run is not complete. Empty means complete."""
    owed = fixes_owed(state, tree)
    reasons: list[str] = []
    for layer in required_layers(state, owed):
        reasons += _layer_reasons(layer, state, owed, tree)
    if state.get("ended") and (tree is None or tree != state.get("base_tree")):
        reasons.append(
            "this fix run ended without a fix, but the tree is not the one it started from; "
            "revert what is left of the fix"
        )
    if state.get("no_fix"):
        base = state.get("base_tree")
        if base and tree and tree != base:
            reasons.append(
                "this run was started with `no-fix`, but the working tree changed "
                "after it started"
            )
    return reasons


def next_owed(state: dict, tree: str | None) -> str | None:
    """The first required layer, in pipeline order, that is not satisfied; None when none is.

    A run can still be incomplete when this is None: a `no-fix` run whose tree changed owes
    no layer, only an abort, and `outstanding` says so. An L3 that planned fixes makes L4
    next through `fixes_owed`, so a run paused between L3 and L4 resumes at Step 4.
    """
    owed = fixes_owed(state, tree)
    for layer in required_layers(state, owed):
        if _layer_reasons(layer, state, owed, tree):
            return layer
    return None


def _fixes_planned(state: dict) -> bool:
    """L3 planned at least one fix.

    Whatever L4 later reports: an `L4 --fixes 0` used to cancel the plan, so L5 to L5.6
    dropped out and L6 followed L4 directly. A plan whose fixes were all parked still
    passes through L5.6, where `--no-proofs --parked` accounts for them.
    """
    plan = _layers(state).get("L3")
    if not isinstance(plan, dict):
        return False
    counts = plan.get("counts")
    return _int(counts.get("to_fix") if isinstance(counts, dict) else 0) > 0


def legacy_commit_reasons(state: dict) -> list[str]:
    """The 0.10.x guard's `evaluate`, verbatim."""
    reasons: list[str] = []
    tier = str(state.get("tier", "")).upper()
    if tier not in LEGACY_FIX_REQUIRED:
        return [f"run state names an unknown tier {tier!r}"]
    layers = state.get("layers")
    if not isinstance(layers, dict):
        return ["run state has no 'layers' object"]
    if state.get("no_fix"):
        reasons.append(_NO_FIX_REASON)
    required = list(LEGACY_CORE_REQUIRED)
    if _int(state.get("fixes_applied")) > 0:
        required.extend(LEGACY_FIX_REQUIRED[tier])
    for layer in required:
        entry = layers.get(layer)
        if not entry:
            reasons.append(f"{layer} has no recorded verdict (tier {tier})")
        elif str(entry.get("status", "")).lower() in LEGACY_BAD_STATUS:
            reasons.append(f"{layer} is recorded as {entry.get('status')}")
    gate = layers.get("L6")
    if isinstance(gate, dict):
        verdict = str(gate.get("detail", "")).strip().upper()
        if not verdict:
            reasons.append(
                "L6 was recorded without a verdict; record it as "
                "--detail APPROVED, REVISE or BLOCKED"
            )
        elif verdict != APPROVING_VERDICT:
            reasons.append(f"the L6 architect gate returned {verdict}, not {APPROVING_VERDICT}")
    return reasons


def commit_reasons(state: dict, tree: str | None) -> list[str]:
    """Why a commit may not proceed against this open run. Empty means allowed."""
    if is_legacy(state):
        return legacy_commit_reasons(state)
    tier = str(state.get("tier", "")).upper()
    if tier not in TIERS:
        return [f"run state names an unknown tier {tier!r}"]
    if not isinstance(state.get("layers"), dict):
        return ["run state has no 'layers' object"]
    reasons = [PAUSED_REASON] if state.get("paused") else []
    if state.get("no_fix"):
        reasons.append(_NO_FIX_REASON)
    if state.get("ended"):
        reasons.append("this fix run ended without a fix, so it has nothing to commit; close it")
    return reasons + outstanding(state, tree)


# --- L1 dispatch --------------------------------------------------------------

#: The subagent types audit-fix.md dispatches as L1 auditors (its auditor tables).
L1_AUDITOR_TYPES = frozenset({
    "code-auditor", "bug-auditor", "security-auditor", "perf-auditor", "doc-auditor",
    "env-validator", "numeric-auditor", "dep-auditor", "deploy-auditor",
})
#: The two files Step 1 leaves in the run directory: the receipt of `bugs brief --out`
#: and the saved hosted `recall_records` answer.
BRIEF_FILES = ("local-prior.json", "prior-records.json")
#: Text only a prompt holding a Step 1 brief carries, whichever path built it: the reader's
#: marker, the local render's heading, the ledger form's heading, the hosted block's heading.
BRIEF_MARKS = (
    "<!-- recall:auditor-brief -->",
    "LOCAL AUDITOR MEMORY",
    "PRIOR FIXES IN THESE FILES",
    "PRIOR BUGS AT THE CHANGED CODE",
)
#: One BUG or LESSON line of a reader block: (kind, record id, match label). The one definition
#: of the line, read here by the launch guard and by `pipeline_state` for the run summary.
BRIEF_LINE = re.compile(r"^(BUG|LESSON) (\S+) \[([^\]\n]*)", re.MULTILINE)


def brief_ids(block: str) -> list[str]:
    """The record ids a reader block lists, one per BUG or LESSON line, in order."""
    return [record_id for _kind, record_id, _match in BRIEF_LINE.findall(block)]


def dispatch_reasons(root, state: dict, agent_type: str, prompt: str) -> list[str]:
    """Why this L1 auditor may not be launched yet against the run open at `root`.

    `pipeline record L1` already refuses a run whose directory holds no brief, but it runs
    after the auditors return, so a brief built and never pasted passed it. Measured
    2026-10-28: run 20261028T090755Z wrote an `ok` receipt at 09:07:58Z and dispatched three
    auditors without it 41 s later. This is the check at the launch itself: once the receipt
    exists, the prompt must carry the brief, and every record id the receipt lists.
    """
    if is_legacy(state) or str(state.get("mode", "DIFF")).upper() not in ("DIFF", "HUNT"):
        return []
    if agent_type.rsplit(":", 1)[-1] not in L1_AUDITOR_TYPES:
        return []
    layers = state.get("layers")
    if isinstance(layers, dict) and "L1" in layers:
        return []
    run_id = state.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return ["run state has no run_id, so the Step 1 brief cannot be found"]
    run = pathlib.Path(root) / EXCLUDED / "runs" / run_id
    where = f"{EXCLUDED}/runs/{run_id}"
    if not any((run / name).is_file() for name in BRIEF_FILES):
        return [
            f"Step 1 has not built the prior-bugs brief: {where}/ holds neither "
            f"{BRIEF_FILES[0]} nor {BRIEF_FILES[1]}. Run `python -P -m cca_checks bugs brief "
            f"--root <target Git root> --out {where}/{BRIEF_FILES[0]} --files <FILES>` (on "
            "Python 3.10, which has no -P, run it without -P from outside the audited "
            "repository, with --root and --out given as absolute paths) and paste its output "
            "into this prompt"
        ]
    if not any(mark in prompt for mark in BRIEF_MARKS):
        return [
            "this auditor prompt does not carry the Step 1 brief; paste the complete output of "
            "`bugs brief` (or the hosted PRIOR BUGS block) into it, as Step 1 says"
        ]
    try:
        receipt = json.loads((run / BRIEF_FILES[0]).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []  # the hosted path: its block is checked by its heading above
    except (OSError, ValueError):
        return [f"{where}/{BRIEF_FILES[0]} is unreadable; build the brief again"]
    block = receipt.get("block") if isinstance(receipt, dict) else None
    missing = [i for i in brief_ids(block if isinstance(block, str) else "") if i not in prompt]
    if missing:
        return [
            f"this auditor prompt leaves out {len(missing)} record(s) the Step 1 brief lists "
            f"({', '.join(missing[:3])}{', ...' if len(missing) > 3 else ''}); paste the "
            "complete brief, not a summary of it"
        ]
    return []


# --- edits under audit ----------------------------------------------------------------

#: The subagent type that applies fixes: `cca-fixer.md`, dispatched once per fix (Step 4).
FIXER_TYPE = "fixer"


def edit_reasons(root, state: dict, agent_type: str, path) -> list[str]:
    """Why an edit tool may not write `path` while the run at `root` is open.

    Step 4 hands each fix to its own fixer agent, so a fix arrives with its finding, its files
    and its journal rows, and nothing else changes with it. Measured 2026-12-13: an opencode
    run's orchestrator applied the fix itself with its own edit tool, and nothing refused it.
    So, outside `.claude/audits/` (the run's own files), only the fixer writes, and only once
    L3 has planned the fixes; a no-fix or paused run takes no edit at all. `agent_type` is the
    hook payload's: absent ("") for the session's own calls, the subagent's type inside one.
    """
    if is_legacy(state):
        return []
    try:
        relative = pathlib.Path(path).resolve().relative_to(pathlib.Path(root).resolve())
    except (OSError, ValueError):
        return []
    if relative.parts[:2] == tuple(EXCLUDED.split("/")):
        return []
    if state.get("paused"):
        return [PAUSED_REASON]
    if state.get("no_fix"):
        return ["this is a no-fix run: the code under audit is not edited"]
    if agent_type.rsplit(":", 1)[-1] != FIXER_TYPE:
        return [
            f"only the fixer agent edits the code under audit while the run is open; "
            f"dispatch `{FIXER_TYPE}` (in opencode `cca-{FIXER_TYPE}`) with this fix, one agent "
            "per fix, as Step 4 says. Files of the run itself go under .claude/audits/"
        ]
    layers = state.get("layers")
    if not (isinstance(layers, dict) and "L3" in layers):
        return ["the fixer edits once L3 has planned the fixes (Step 3)"]
    if state.get("per_bug") and not _fixes_planned(state):
        return ["L3 planned no fix in this run: each queued finding is edited in its own fix "
                "run, once this one is closed"]
    return []


#: The skills an `/audit-fix` command line starts, by the name the Skill tool is given.
AUDIT_SKILLS = ("audit-fix", "audit-fix-v2")
#: The words the Arguments section of `audit-fix.md` reads as arguments rather than paths.
AUDIT_KEYWORDS = frozenset({
    "bugs", "commit", "continue", "deep", "deferred", "fast", "files", "hunt", "no-fix", "no-pr",
    "p1-only",
})
_AUDIT_COMMAND = re.compile(r"(?:^|(?<=[\s`>(]))/(audit-fix(?:-v2)?)(?=[\s`]|$)", re.MULTILINE)
_SLASH_COMMAND = re.compile(
    r"<command-name>/?(audit-fix(?:-v2)?)</command-name>.*?<command-args>(.*?)</command-args>",
    re.DOTALL,
)


def _audit_token(token: str) -> str:
    """One argument as `audit-fix.md` reads it: a keyword folded to lower case, a path in
    forward slashes with no leading `./` or trailing `/`."""
    if token.lower() in AUDIT_KEYWORDS:
        return token.lower()
    path = token.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path.rstrip("/") or path


def _is_argument(token: str, cwd: str) -> bool:
    """Whether a word after `/audit-fix` in prose still belongs to the command line."""
    if token.lower() in AUDIT_KEYWORDS or token.isdigit():
        return True
    if any(c in token for c in "/\\.*"):
        return True
    try:
        return bool(cwd) and (pathlib.Path(cwd) / token).exists()
    except (OSError, ValueError):
        return False


def audit_commands(text: str, cwd: str) -> list[tuple[str, list[str]]]:
    """Every `/audit-fix` command line in a prompt: (skill name, normalised arguments).

    A command typed in the client arrives as `<command-name>` and `<command-args>` tags. A
    command written into a brief or a message from another session is prose, so its
    arguments run to the end of the line or a closing backtick, and stop at the first word
    that is neither an argument keyword, a number nor a path: `hunt a.py for bugs in F:` reads
    as `hunt a.py`.
    """
    found = [(name, [_audit_token(t) for t in args.split()])
             for name, args in _SLASH_COMMAND.findall(text)]
    if found:
        return found
    for match in _AUDIT_COMMAND.finditer(text):
        rest = text[match.end():]
        rest = re.split(r"[`<\n]", rest, maxsplit=1)[0]
        args: list[str] = []
        for token in rest.split():
            token = token.rstrip(",;:).")
            if not token or not _is_argument(token, cwd):
                break
            args.append(_audit_token(token))
        found.append((match.group(1), args))
    return found


def _texts(content) -> list[str]:
    """The text a transcript message carries, leaving out tool results."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [b["text"] for b in content
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]


def prompt_texts(transcript: pathlib.Path) -> list[str]:
    """The text of the prompt the session is answering: the last user turn in the transcript.

    Claude Code writes one JSON object per line. A turn's entries share a `promptId`; its
    tool results and the skill bodies the Skill tool injects (`sourceToolUseID`) are entries
    of that turn too, but no part of what was asked. A message from another session arrives
    as such an entry with `isMeta`, so `isMeta` alone does not exclude one.
    """
    entries = []
    for line in transcript.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "user" \
                and isinstance(entry.get("message"), dict):
            entries.append(entry)
    if not entries:
        return []
    turn = entries[-1].get("promptId")
    asked = [e for e in entries if "sourceToolUseID" not in e
             and _texts(e["message"].get("content"))]
    if turn is not None:
        asked = [e for e in asked if e.get("promptId") == turn]
    elif asked:
        asked = asked[-1:]
    return [t for e in asked for t in _texts(e["message"].get("content"))]


def skill_reasons(skill: str, args: str, transcript: str, cwd: str) -> list[str]:
    """Why this Skill call may not start `/audit-fix` with these arguments.

    The model relays a command written into its prompt to the Skill tool, and the relay can
    drop an argument. Measured 2026-12-09: three sessions were given `/audit-fix hunt
    src/mutmut/reachability.py no-fix bugs`; one called the skill with `hunt
    src/mutmut/reachability.py no-fix`, so its run opened with the full profile. The skill
    can only read the arguments it is given, so the check is here, against the prompt.
    A prompt holding no `/audit-fix` command (a later turn, a plain request) is not judged,
    and the transcript is read only for an audit-fix skill.
    """
    name = skill.rsplit(":", 1)[-1]
    if name not in AUDIT_SKILLS or not transcript:
        return []
    texts = prompt_texts(pathlib.Path(transcript))
    commands = [c for text in texts for c in audit_commands(text, cwd) if c[0] == name]
    if not commands:
        return []
    given = sorted(_audit_token(t) for t in args.split())
    if any(sorted(wanted) == given for _, wanted in commands):
        return []
    asked = " | ".join(" ".join(wanted) for _, wanted in commands)
    return [f"the prompt asks for `/{name} {asked}`, but this call passes args `{args}`; "
            f"call the {name} skill again with args exactly `{asked}`"]
