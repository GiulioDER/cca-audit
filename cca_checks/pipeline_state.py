"""Run state for the CCA audit+fix pipeline, and the commit gate built on it.

This module holds the state and what a run keeps on disk: its work files, its ledger rows and
its pinned trees. `run_start`, `run_record`, `run_pause` and `run_close` change a run through it.

WHY THIS EXISTS. Every layer of `/audit-fix` was, until this module, enforced by
prose: the command file says "This is a DETERMINISTIC workflow -- follow every
step exactly" and nothing whatsoever checked that it had been. An orchestrator
that skipped L2.5 (anti-hallucination) or L6 (architect gate) and committed
anyway produced a diff that is *indistinguishable* from a fully verified one:
same commit message shape, same file list, same claimed provenance. That is
worse than not auditing, because the fixes then ship carrying the authority of a
pipeline that did not run.

The failure is structural rather than incidental, and the cause is worth naming:
the pipeline's steps are ~49KB of text (measured 2026-10-10:
git show origin/master:cca_checks/plugin/commands/audit-fix.md | wc -c) read once,
at the top of a run, and they then have to survive six to eleven subagents
returning long reports. By Step 2 they sit far behind the most recent tokens, while
the agent harness carries standing instructions that compete with them directly ("do not add further
review passes", "when you have enough information to act, act"). Prose loses
that contest reliably. So the gates stop being prose here.

DESIGN: FAIL CLOSED, BUT ONLY WHEN A RUN IS OPEN. No state file means no audit
is in flight and this module has no opinion about your commit. Once `run_start.start()`
has been called, a commit is refused until the tier's required layers each carry
a recorded verdict. The escape hatch is `run_close.abort()`, which is explicit, recorded
and dated, unlike the silent skip it replaces.

A NOTE ON WHAT THIS DOES NOT PROVE. `run_record.record()` is called by the same
orchestrator the gate constrains, so it cannot show that a layer was performed *well*. It
shows the layer was reached and given a verdict. That bound is worth stating
plainly rather than overselling: this stops a layer being skipped silently, not a
layer being run badly. Catching the second is what L2.5 and L5.6 are for, and
they only get the chance if they are reached at all.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass, field

from cca_checks import disposition_ledger, fix_queue, layer_outputs

__all__ = [
    "CommitDecision", "LAYERS", "MODES", "OUTPUT_LAYERS", "PipelineState", "RecordRefused",
    "TIERS", "current_tree", "load", "outstanding", "required_layers", "state_path",
    "verify_commit_allowed",
]


def _load_core():
    # By path, not by import: the core also has to load from a user's
    # .claude/hooks/ directory where no package exists, and one loader for both
    # places means one copy of the rules.
    path = pathlib.Path(__file__).resolve().parent / "plugin" / "hooks" / "cca_gate_core.py"
    spec = importlib.util.spec_from_file_location("cca_gate_core", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the gate core from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


core = _load_core()
LAYERS = core.LAYERS
TIERS = core.TIERS
MODES = core.MODES
#: `bugs` dispatches only the auditors that raised proven bugs: code, bug (with its STAKES and
#: DAT scopes), security and env. See docs/specs/2026-12-07-converge-mode-design.md.
PROFILES = ("full", "bugs")
OUTPUT_LAYERS = core.OUTPUT_LAYERS
#: A run id names a directory, so only characters every filesystem accepts.
_RUN_ID = re.compile(r"[A-Za-z0-9._-]+")

_PAUSED = (
    "the run is paused; run `pipeline resume` (`python -m cca_checks pipeline resume`) "
    "to continue it, or retire it with `pipeline abort --reason`"
)


class RecordRefused(ValueError):
    """A layer that may not be recorded yet, or not with these numbers."""


class _Unset:
    """Marks a `tree` argument the caller did not pass: None is a real fingerprint answer."""


#: Default for every `tree=` parameter. The fingerprint runs `git add -A` over a copy of
#: the index, the costliest thing these functions do, so a caller answering several
#: questions about one run computes it once with `current_tree` and passes it to each.
_UNSET = _Unset()


def state_path(root: str | pathlib.Path = ".") -> pathlib.Path:
    return core.state_file(root)


@dataclass
class PipelineState:
    run_id: str
    tier: str
    mode: str = "DIFF"
    no_fix: bool = False
    started_utc: str = ""
    fixes_applied: int = 0
    layers: dict = field(default_factory=dict)
    schema: int = 1
    base_tree: str | None = None
    #: A run started by a version that owes L5.4. Old runs lack the key and owe nothing new.
    fix_audit: bool = False
    #: The tree when L3 was recorded: the state the fix audit measures the fixes against.
    prefix_tree: str | None = None
    seq: int = 0
    stop_refusals: int = 0
    stop_logged: bool = False
    paused: dict | None = None
    base_commit: str | None = None
    parent: str | None = None
    #: The Claude Code session that opened the run (`CLAUDE_CODE_SESSION_ID` at `start`), so
    #: the stop guard holds that session only. None when started outside Claude Code.
    owner_session: str | None = None
    client: str | None = None
    auditors: list[str] = field(default_factory=list)
    profile: str = "full"
    checkpoints: dict = field(default_factory=dict)
    #: A run started by a version that queues its P1 and P2 findings for a run each. An older
    #: run lacks the key and finishes with the one batch of fixes it planned.
    per_bug: bool = False
    #: The user asked that no fix of this audit be pushed (`no-pr`).
    no_pr: bool = False
    #: HEAD when the run started: what tells the commits it made.
    start_commit: str | None = None
    #: FIX only: the queued finding this run fixes; `parent` is the audit run that queued it.
    finding: str | None = None
    #: FIX only: how the run ended without a fix (`fix_runs.end`), and why.
    ended: dict | None = None
    #: DEFERRED only: where its P3 commit and its queue land, decided at `start` (the fields
    #: of `landing.Landing`); a queue of any other run decides at its first fix run.
    landing: dict | None = None

    def to_json(self) -> dict:
        return {
            "schema": self.schema, "run_id": self.run_id, "tier": self.tier,
            "mode": self.mode, "no_fix": self.no_fix, "started_utc": self.started_utc,
            "fixes_applied": self.fixes_applied, "base_tree": self.base_tree,
            "fix_audit": self.fix_audit, "prefix_tree": self.prefix_tree,
            "seq": self.seq, "stop_refusals": self.stop_refusals,
            "stop_logged": self.stop_logged, "paused": self.paused, "layers": self.layers,
            "base_commit": self.base_commit, "parent": self.parent,
            "owner_session": self.owner_session,
            "client": self.client, "auditors": self.auditors, "profile": self.profile,
            "checkpoints": self.checkpoints, "per_bug": self.per_bug, "no_pr": self.no_pr,
            "start_commit": self.start_commit, "finding": self.finding,
            "ended": self.ended,
            "landing": self.landing,
        }

    @classmethod
    def from_json(cls, raw: dict) -> PipelineState:
        tier = str(raw.get("tier", "")).upper()
        if tier not in TIERS:
            raise ValueError(
                f"unknown tier {tier!r} in run state (expected one of {', '.join(TIERS)})"
            )
        layers = raw.get("layers")
        if not isinstance(layers, dict):
            raise ValueError("run state 'layers' is missing or is not an object")
        return cls(
            run_id=str(raw.get("run_id", "")), tier=tier,
            mode=str(raw.get("mode", "DIFF")).upper(),
            no_fix=bool(raw.get("no_fix", False)),
            started_utc=str(raw.get("started_utc", "")),
            fixes_applied=int(raw.get("fixes_applied", 0) or 0),
            layers=layers,
            schema=int(raw.get("schema", 1) or 1),
            base_tree=raw.get("base_tree"),
            fix_audit=bool(raw.get("fix_audit", False)),
            prefix_tree=raw.get("prefix_tree") if isinstance(raw.get("prefix_tree"), str) else None,
            seq=int(raw.get("seq", 0) or 0),
            stop_refusals=int(raw.get("stop_refusals", 0) or 0),
            stop_logged=bool(raw.get("stop_logged", False)),
            paused=raw.get("paused") if isinstance(raw.get("paused"), dict) else None,
            base_commit=raw.get("base_commit") if isinstance(raw.get("base_commit"), str) else None,
            parent=raw.get("parent") if isinstance(raw.get("parent"), str) else None,
            owner_session=(
                raw.get("owner_session") if isinstance(raw.get("owner_session"), str) else None
            ),
            client=raw.get("client"), auditors=raw.get("auditors", []),
            profile=str(raw.get("profile", "full")),
            checkpoints=raw.get("checkpoints", {}),
            per_bug=bool(raw.get("per_bug", False)), no_pr=bool(raw.get("no_pr", False)),
            start_commit=(
                raw.get("start_commit") if isinstance(raw.get("start_commit"), str) else None
            ),
            finding=raw.get("finding") if isinstance(raw.get("finding"), str) else None,
            ended=raw.get("ended") if isinstance(raw.get("ended"), dict) else None,
            landing=raw.get("landing") if isinstance(raw.get("landing"), dict) else None,
        )

    @property
    def legacy(self) -> bool:
        return self.schema != core.SCHEMA


@dataclass
class CommitDecision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    run_id: str = ""


def load(root: str | pathlib.Path = ".") -> PipelineState | None:
    raw = core.read_state(root)
    return None if raw is None else PipelineState.from_json(raw)


def _write(state: PipelineState, root) -> None:
    core.write_state(root, state.to_json())


def _git(root, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    """Run git in `root` with the gate's trusted git; None when it cannot run."""
    git = core._git_exe(core._top_hint(str(pathlib.Path(root).resolve())))
    if git is None:
        return None
    try:
        return subprocess.run([git, "-C", str(root), *args], capture_output=True,
                              timeout=core.FINGERPRINT_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def _commit_of(root, rev: str) -> str | None:
    """The full sha `rev` names; None when it names no commit."""
    done = _git(root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if done is None or done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace").strip() or None


def _is_ancestor(root, sha: str) -> bool:
    """True when `sha` is an ancestor of HEAD. A value starting with `-` is never one: the
    value can come from a summary file, and git would read it as an option."""
    if sha.startswith("-"):
        return False
    done = _git(root, "merge-base", "--is-ancestor", sha, "HEAD")
    return done is not None and done.returncode == 0


def forget_if_done(root) -> None:
    """Take `root` out of the open run registry, unless its fix queue still has findings to fix:
    the Stop hook finds a queue below the session's directory through that registry."""
    if core.open_queue(root) is None:
        _registry("unregister", root)


def _registry(action: str, *args) -> None:
    """Update the open run registry; a failure is a warning, never a refusal.

    The registry only helps the hooks find a run opened below the session's directory.
    A run it does not list is still found from its own directory, so losing an update
    costs reach, not safety, and must not stop the pipeline.
    """
    try:
        getattr(core, action)(*args)
    except Exception as exc:  # noqa: BLE001 (see the docstring)
        # Not `core.registry_path()` here: it is what may have failed (no home directory).
        print(
            f"warning: could not update the CCA run registry ({exc.__class__.__name__}: "
            f"{exc}); the hooks will find this run only from its own directory",
            file=sys.stderr,
        )


def _refuse_over_open_queue(root) -> None:
    """Refuse a new audit while an earlier one still has findings to fix in this checkout."""
    try:
        queue = fix_queue.unfinished(root)
    except fix_queue.QueueError as exc:
        raise RecordRefused(str(exc)) from exc
    if queue is not None:
        raise RecordRefused(
            f"the fix queue of run {queue['run_id']} still has findings to fix; carry on with "
            "`/audit-fix continue`, or end it with `python -m cca_checks pipeline queue stop "
            f'--run {queue["run_id"]} --reason "<why>"`'
        )


LEDGER = ".claude/audits/AUDITOR_SCORECARD.jsonl"

#: The verdict rows L2.5 was recorded with, under .claude/audits/runs/<run_id>/.
L25_LEDGER = "L2.5-ledger.json"


def ledger_path(root: str | pathlib.Path = ".") -> pathlib.Path:
    return pathlib.Path(root) / LEDGER


def ledger_rows(root: str | pathlib.Path = ".") -> tuple[list[dict], int]:
    """(rows of the disposition ledger in force, malformed lines); the one reader every gate uses.

    A row that a later correction withdrew is left out (`disposition_ledger.withdrawn`).
    """
    return _ledger(root)


def _ledger(root) -> tuple[list[dict], int]:
    """(rows of the disposition ledger in force, malformed lines).

    Read as `utf-8-sig`: a ledger created by Windows PowerShell 5.1 starts with a BOM, which
    would make its first row malformed and refuse L2.5. A byte that is not UTF-8 is replaced, so
    one bad row stops no run.
    """
    path = ledger_path(root)
    rows: list[dict] = []
    malformed = 0
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if isinstance(row, dict):
            rows.append(row)
    return disposition_ledger.in_force(rows), malformed


def _ledger_mentions(root, run_id: str) -> bool:
    return any(str(row.get("run_id")) == run_id for row in _ledger(root)[0])


def _ledger_rows(root, run_id: str) -> tuple[dict[str, int], int]:
    """(disposition rows for run_id tallied by verdict, malformed lines). Outcome rows
    carry no `verdict` key and are not dispositions (Review Focus 4)."""
    rows, malformed = _ledger(root)
    tally: dict[str, int] = {}
    for row in rows:
        if "verdict" in row and str(row.get("run_id")) == run_id:
            verdict = str(row.get("verdict"))
            tally[verdict] = tally.get(verdict, 0) + 1
    return tally, malformed


def _verdict_rows(root, run_id: str, verdict: str) -> list[dict]:
    """The disposition rows of `run_id` that carry `verdict`, in ledger order."""
    return [row for row in _ledger(root)[0]
            if str(row.get("run_id")) == run_id and row.get("verdict") == verdict]


def _run_verdicts(root, run_id: str) -> list[dict]:
    """Every disposition row of `run_id` in force, in ledger order."""
    return [row for row in _ledger(root)[0]
            if "verdict" in row and str(row.get("run_id")) == run_id]


def _ledger_digest(rows: list[dict]) -> str:
    """One digest of verdict rows, the same for rows put back in another order by corrections."""
    keys = sorted(
        disposition_ledger.row_key({k: v for k, v in row.items() if k not in ("ts", "corrects")})
        for row in rows)
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()


def _changed_ledger(state: PipelineState, root) -> str | None:
    """Why the run may not close when its verdict rows changed after L2.5 was recorded, or None.

    An L2.5 without a digest is not compared: an older version recorded it, the audit run gave it,
    or its tier owes no ledger. Nor is one recorded before the current L2, which is owed again.
    """
    entry = state.layers.get("L2.5")
    if not isinstance(entry, dict) or "ledger" not in entry:
        return None
    if entry.get("seq", 0) <= state.layers.get("L2", {}).get("seq", 0) or \
            entry["ledger"] == _ledger_digest(_run_verdicts(root, state.run_id)):
        return None
    end = ""
    if not state.ended and "L4" not in state.layers:
        end = (
            ". If the change is right instead, correct the L2.5 file, record L2.5 again, then each "
            "later layer this run owes. If one of those records is refused, do what its refusal "
            "says; end the run with `python -m cca_checks pipeline abort --reason \"<why>\"` only "
            "when that cannot be done")
    elif not state.ended:
        end = (
            ". If the change is right instead and this run made no fix, correct the L2.5 file, "
            "record L2.5 again, then each later layer this run owes. If it made one, undo this "
            "run's own uncommitted edits, end the run with `python -m cca_checks pipeline abort "
            "--reason \"<why>\"`, tell the user of any commit it made, and start again (a fix run "
            "with `/audit-fix continue`)")
    return (
        "the verdict rows of this run in the disposition ledger are not the ones L2.5 was recorded "
        "with, so the ledger no longer says what this run settled. Put them back: append every row "
        f'of .claude/audits/runs/{state.run_id}/{L25_LEDGER} with "corrects": "<why>", and '
        "withdraw the rows of any finding that file does not hold (Step 2.5b)" + end
    )


def _layer_count(state: PipelineState, layer: str, key: str) -> int | None:
    entry = state.layers.get(layer)
    if not isinstance(entry, dict):
        return None
    value = (entry.get("counts") or {}).get(key)
    return None if value is None else int(value)


def _queues(state: PipelineState) -> bool:
    """Whether this run leaves its P1 and P2 findings to a fix run each."""
    return state.per_bug and state.tier != "LITE" and state.mode != "FIX"


def _pin_ref(run_id: str, name: str) -> str:
    return f"refs/cca/{run_id}/{name}"


def pin_tree(state: PipelineState, name: str, tree: str, root) -> None:
    """Point `refs/cca/<run_id>/<name>` at `tree`. The fingerprint writes its tree through a
    temporary index, so nothing else references it, and `git gc` would prune it from under the
    fix diff, the revert check and the red proofs."""
    ref = _pin_ref(state.run_id, name)
    proc = _git(root, "update-ref", ref, tree)
    if proc is None or proc.returncode != 0:
        why = "git could not run" if proc is None else proc.stderr.decode("utf-8", "replace")
        why = why.strip()
        raise RecordRefused(
            f"tree {tree} could not be pinned as {ref} ({why}); fix git and record again, or "
            "abort this run and start one with a plain --run-id"
        )


def _unpin(run_id: str, root) -> str:
    """Delete the run's `refs/cca/<run_id>/` refs; '' when done, else a note for the log.

    A failure is noted, not raised: close and abort are how a run with a broken git is
    retired, and a leftover ref costs only the objects it keeps."""
    listed = _git(root, "for-each-ref", "--format=%(refname)", f"refs/cca/{run_id}/")
    failed = listed is None or listed.returncode != 0
    for ref in [] if listed is None or failed else listed.stdout.decode("utf-8").split():
        done = _git(root, "update-ref", "-d", ref)
        failed = failed or done is None or done.returncode != 0
    # a note, not a "|": the log line is a Markdown table row
    return f" (refs/cca/{run_id}/ left in place)" if failed else ""


def _store_prefix_tree(state: PipelineState, tree: str | None, root) -> None:
    """Keep the tree the first L3 record saw: the fix audit measures every fix from it."""
    if tree is None:
        raise RecordRefused(
            "L3 cannot be recorded: the working tree could not be fingerprinted "
            "(git missing from PATH, older than 2.31, or timed out)"
        )
    if state.prefix_tree is None:
        pin_tree(state, "prefix", tree, root)
        state.prefix_tree = tree
    elif tree != state.prefix_tree and "L4" in state.layers:
        # A second prefix_tree taken after the fixes would hide them from the fix audit.
        raise RecordRefused(
            "L3 cannot be recorded again after L4 at a different tree: the fixes are measured "
            f"from the tree L3 first stored ({state.prefix_tree}). Revert the edits to record "
            "L3 again, or carry on from L4"
        )


def _read_output(layer: str, output, root) -> bytes:
    """The bytes of a layer's output file.

    Refused unless the file lies inside `<root>/.claude/audits/` (the one place the tree
    fingerprint ignores: a file anywhere else in the working tree is an edit, which makes
    L4 onward owed), exists, and is JSON.
    """
    what = OUTPUT_LAYERS.get(layer, "the architect's ACCEPT or REJECT per false positive")
    where = f".claude/audits/out/{layer}.json"
    if output is None or not str(output).strip():
        raise RecordRefused(
            f"{layer} needs --output <file>: a JSON file holding {what}. Write it under "
            f".claude/audits/ (for example {where}), then record again"
        )
    path = pathlib.Path(output)
    if not path.is_absolute():
        # Relative to the run root, like every other path the run names, not to the cwd.
        path = pathlib.Path(root) / path
    audits = pathlib.Path(root) / core.EXCLUDED
    if not core._inside(str(path), str(audits)):
        raise RecordRefused(
            f"{layer} --output {output} is outside .claude/audits/; write it there (for "
            f"example {where}) and record again. A file anywhere else in the working tree "
            "changes the tree fingerprint, which makes L4 onward owed"
        )
    if not path.is_file():
        raise RecordRefused(
            f"{layer} --output {output} does not exist; write {what} to it as JSON, then "
            "record again"
        )
    try:
        data = path.read_bytes()
        json.loads(data)
    except (OSError, ValueError) as exc:
        raise RecordRefused(
            f"{layer} --output {output} is not readable JSON ({exc.__class__.__name__}: "
            f"{exc}); it must hold {what}"
        ) from exc
    return data


def _stored_json(state: PipelineState, layer: str, root) -> object | None:
    """The work file `layer` stored in this run, parsed; None when absent or unreadable.

    Parsed from bytes, as `_read_output` parsed it: `json.loads` on bytes accepts a UTF-8 BOM
    (Windows PowerShell 5.1 writes one) and on text it does not, so reading the stored copy
    as text would refuse a file `record` had accepted.
    """
    entry = state.layers.get(layer)
    rel = entry.get("output") if isinstance(entry, dict) else None
    if not rel:
        return None
    try:
        return json.loads((pathlib.Path(root) / rel).read_bytes())
    except (OSError, ValueError):
        return None


def _stored_l2(state: PipelineState, root) -> list:
    """L2's stored findings, held to the shape L2 is now recorded in.

    A run recorded by an earlier version stored whatever it was given, and a later layer
    reads these ids and priorities back, so the refusal names the stored file.
    """
    l2 = _stored_json(state, "L2", root)
    if not isinstance(l2, list):
        raise layer_outputs.ShapeError("L2's stored file is missing or unreadable; record L2 again")
    try:
        return layer_outputs.l2_findings(l2, len(l2))
    except layer_outputs.ShapeError as exc:
        raise layer_outputs.ShapeError(
            f"L2's stored file does not have the finding shape ({exc}); record L2 again"
        ) from exc


def finding_checkpoints(state: PipelineState, tree: str | None) -> dict:
    """Expose the saved evidence and whether it is current for this L2 and tree."""
    l2_seq = state.layers.get("L2", {}).get("seq")
    return {
        finding_id: {
            **entry,
            "current": tree is not None and entry["tree"] == tree and entry["l2_seq"] == l2_seq,
        }
        for finding_id, entry in state.checkpoints.items()
    }


def _stored_l25(state: PipelineState, root, l2_ids: list) -> dict[str, str]:
    """L2.5's stored verdicts (id to verdict), held to the shape and counts it was recorded with."""
    l25 = _stored_json(state, "L2.5", root)
    if not isinstance(l25, list):
        raise layer_outputs.ShapeError(
            "L2.5's stored file is missing or unreadable; record L2.5 again"
        )
    entry = state.layers.get("L2.5")
    recorded = entry.get("counts") if isinstance(entry, dict) else None
    try:
        return layer_outputs.l25_verdicts(l25, recorded or {}, l2_ids)
    except layer_outputs.ShapeError as exc:
        raise layer_outputs.ShapeError(
            f"L2.5's stored file does not have the verdict shape ({exc}); record L2.5 again"
        ) from exc


def _store_output(state: PipelineState, layer: str, data: bytes, root) -> str:
    """Copy a layer's output into the run's directory; return its posix path under root."""
    run_dir = state.run_id
    if not run_dir or run_dir in (".", "..") or pathlib.PurePath(run_dir).name != run_dir:
        raise RecordRefused(
            f"run id {state.run_id!r} cannot name a directory under .claude/audits/runs/; "
            "abort this run and start one with a plain --run-id"
        )
    rel = f".claude/audits/runs/{run_dir}/{layer}.json"
    dest = pathlib.Path(root) / rel
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except OSError as exc:
        raise RecordRefused(
            f"{layer} output could not be stored at {rel} ({exc.__class__.__name__}: {exc}); "
            "abort this run and start one with a plain --run-id"
        ) from exc
    return rel


def _store_run_file(state: PipelineState, name: str, value: object, root) -> None:
    """Write `value` as JSON to `name` in this run's directory, atomically."""
    dest = pathlib.Path(root) / ".claude" / "audits" / "runs" / state.run_id / name
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, dest)
    except OSError as exc:
        raise RecordRefused(
            f"{name} could not be written under .claude/audits/runs/{state.run_id}/ "
            f"({exc.__class__.__name__}: {exc}); fix the cause and record again"
        ) from exc


def current_tree(state: PipelineState, root: str | pathlib.Path = ".") -> str | None:
    """The fingerprint this run is judged against; a 0.10.x run is never judged by one."""
    return None if state.legacy else core.fingerprint(root)


def _tree(state: PipelineState, root, tree: str | None | _Unset) -> str | None:
    return current_tree(state, root) if isinstance(tree, _Unset) else tree


def required_layers(state: PipelineState, root: str | pathlib.Path = ".", *,
                    tree: str | None | _Unset = _UNSET) -> tuple[str, ...]:
    if state.legacy:
        required = list(core.LEGACY_CORE_REQUIRED)
        if state.fixes_applied > 0:
            required.extend(core.LEGACY_FIX_REQUIRED[state.tier])
        return tuple(required)
    raw = state.to_json()
    return core.required_layers(raw, core.fixes_owed(raw, _tree(state, root, tree)))


def outstanding(state: PipelineState, root: str | pathlib.Path = ".", *,
                tree: str | None | _Unset = _UNSET) -> list[str]:
    """What this run still owes before it may close. Legacy runs owe nothing here."""
    if state.legacy:
        return []
    reasons = core.outstanding(state.to_json(), _tree(state, root, tree))
    changed = _changed_ledger(state, root)
    return [*reasons, changed] if changed else reasons


def verify_commit_allowed(state: PipelineState | None, root: str | pathlib.Path = ".", *,
                          tree: str | None | _Unset = _UNSET) -> CommitDecision:
    if state is None:
        return CommitDecision(allowed=True, reasons=["no CCA run is open"])
    reasons = core.commit_reasons(state.to_json(), _tree(state, root, tree))
    return CommitDecision(allowed=not reasons, reasons=reasons, run_id=state.run_id)
