"""Which findings a closed run deferred, and whether a second pass over them is worth it.

Pure rules over files already on disk: the summary `pipeline close` writes for every
completed run, and the L2 and L4 files that run stored. No git and no run state here: the caller
(`deferred_offer`) supplies what needs them, so these rules test without a repository.
"""

from __future__ import annotations

import json
import pathlib
from dataclasses import asdict, dataclass, field

from . import layer_outputs

SUMMARY_SCHEMA = 1
#: Fewest P3 findings, with no P2 among them, for which a second pass is recommended. A
#: starting value, not a measured one: a deferred run costs at least four agent passes
#: whatever the size of its pool.
DEFERRED_MIN_P3 = 3
_FIXED_COST = "fp-check, the scorecard, differential-review and architect-reviewer"
#: Set by `load_summaries` on a summary it could not bring up to date, and never stored: why
#: that run's pool is not offered (see `_with_parked_pool`).
PARKED_REFUSED = "parked_refused"


def runs_dir(root) -> pathlib.Path:
    return pathlib.Path(root) / ".claude" / "audits" / "runs"


def pool_ids(l25, l3, *, no_fix: bool = False) -> list[str]:
    """The pool: ids L2.5 left unfixed, then ids L3 deferred, each once, in that order.

    L2.5 leaves its DEFERRED ids unfixed in every run. A no-fix run also leaves its CONFIRMED
    ids unfixed: it closes before Step 3, so no L3 planned or deferred them, and pooling them
    is the only way a later deferred pass can fix them.
    """
    unfixed = {"DEFERRED", "CONFIRMED"} if no_fix else {"DEFERRED"}
    ids: list[str] = []
    if isinstance(l25, list):
        ids += [r["id"] for r in l25 if isinstance(r, dict)
                and r.get("verdict") in unfixed and isinstance(r.get("id"), str)]
    if isinstance(l3, dict) and isinstance(l3.get("deferred"), list):
        ids += [i for i in l3["deferred"] if isinstance(i, str)]
    return list(dict.fromkeys(ids))


def _parked_rows(root, run_id: str) -> list[dict]:
    """Outcome rows for `run_id` whose result is `parked`, in ledger order.

    Read as `utf-8-sig`, like the pipeline's own ledger reader: a ledger created by Windows
    PowerShell 5.1 starts with a BOM, which would make its first row unparseable here. A byte that
    is not UTF-8 is replaced, as there.
    """
    path = pathlib.Path(root) / ".claude" / "audits" / "AUDITOR_SCORECARD.jsonl"
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and "verdict" not in row and \
                str(row.get("run_id")) == run_id and row.get("result") == "parked":
            rows.append(row)
    return rows


def parked_count(root, run_id: str) -> int:
    """Outcome rows for `run_id` whose result is `parked`: in a deferred run, findings left to a
    human at Step 6."""
    return len(_parked_rows(root, run_id))


def _attempt_rows(value) -> bool:
    """Whether `value` is a non-empty list of journal rows, each naming its gate and why the
    attempt was rejected: what a later try needs in order not to repeat it."""
    return isinstance(value, list) and bool(value) and all(
        isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k]
                                    for k in ("gate", "reject_reason"))
        for r in value)


def parked_attempts(root, run_id: str, fixes: list[dict]) -> dict[str, list[dict]]:
    """Each finding a parked fix of `run_id` left unfixed, mapped to the attempts that fix made.

    `fixes` is the run's L4 as `layer_outputs.l4_fixes` reads it; a parked fix stays in L4, so
    it names the findings. The last outcome row of a fix id counts, so a row appended again
    corrects an earlier one in this append-only ledger. Raises ValueError for a parked fix L4
    does not hold, or whose row gives no attempts: the deferred pass would retry it blind.
    """
    latest = {str(r.get("fix_id")): r for r in _parked_rows(root, run_id)}
    out: dict[str, list[dict]] = {}
    for fix_id, row in latest.items():
        findings = [f["finding"] for f in fixes if str(f.get("fix_id")) == fix_id]
        if not findings:
            raise ValueError(f"parked fix {fix_id} is not in this run's L4, so the findings "
                             "it leaves unfixed are unknown; record L4 with it")
        if not _attempt_rows(row.get("attempts")):
            raise ValueError(
                f"the parked outcome row of {fix_id} gives no attempts: a list of its "
                "FIX_JOURNAL rows, each with a gate and a reject_reason. Append the row "
                "again with them; the last row of a fix id counts")
        for finding in findings:
            out[finding] = row["attempts"]
    return out


def with_parked(root, run_id: str, pool: list[str],
                fixes: list[dict]) -> tuple[list[str], dict[str, list[dict]]]:
    """`pool`, then each finding a parked fix of `run_id` left unfixed, each id once; and those
    findings' attempts. Raises ValueError as `parked_attempts` does.

    One rule for the summary `pipeline close` writes and for one `load_summaries` rebuilds.
    """
    parked = parked_attempts(root, run_id, fixes)
    return list(dict.fromkeys([*pool, *parked])), parked


def _with_parked_pool(root, raw: dict) -> dict:
    """A first run's summary written before `prior_attempts` existed (0.18.1 or earlier), with
    its parked findings in the pool as `pipeline close` now puts them there.

    That close left a parked finding out of the pool and counted its fix in `human_pending`,
    then deleted the run state a second close would need; so the summary is rebuilt each time
    it is read, from the ledger and the run's stored L4, and the file stays the record of what
    that close wrote. The pending count falls by one per parked fix id, not per row: a row
    appended again to give its attempts was not there at close. A parked fix that cannot be
    placed marks this summary with PARKED_REFUSED, so only this run's pool is refused and every
    other summary still loads. A summary with `prior_attempts`, of a deferred run, or of a run
    that parked nothing is returned as stored.
    """
    if "prior_attempts" in raw or raw.get("mode") == "DEFERRED":
        return raw
    run_id = raw["run_id"]
    fixes_parked = len({str(r.get("fix_id")) for r in _parked_rows(root, run_id)})
    if not fixes_parked:
        return raw
    l4 = runs_dir(root) / run_id / "L4.json"
    try:
        fixes = layer_outputs.l4_fixes(json.loads(l4.read_bytes())) if l4.is_file() else []
    except (OSError, ValueError) as exc:
        return {**raw, PARKED_REFUSED: (
            f"run {run_id} closed before parked findings joined the pool, and its stored L4 "
            f"at {l4.as_posix()} cannot be read ({exc.__class__.__name__}: {exc}), so the "
            "findings its parked fixes left unfixed are unknown; restore that file")}
    try:
        pool, parked = with_parked(root, run_id, raw["pool"], fixes)
    except ValueError as exc:
        return {**raw, PARKED_REFUSED: (
            f"run {run_id} closed before parked findings joined the pool, so they are added "
            f"when its summary is read, but {exc}")}
    return {**raw, "pool": pool, "prior_attempts": parked,
            "human_pending": max(0, raw["human_pending"] - fixes_parked)}


def load_summaries(root) -> tuple[list[dict], list[str]]:
    """Every readable summary, oldest first, and the paths of the unreadable ones."""
    found: list[dict] = []
    unreadable: list[str] = []
    base = runs_dir(root)
    for path in sorted(base.glob("*/summary.json")) if base.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable.append(path.as_posix())
            continue
        # A summary that names another run, or a schema this code does not know, is not
        # loaded: `findings_for` builds a path from its run id, so trusting the file's word
        # over its directory would let one run's summary read another run's L2 file. Nor is
        # one whose pool holds a non-string or whose `human_pending` is not an int (`bool`
        # is not one): the rules below would raise TypeError on it. Nor one whose
        # `prior_attempts` are not attempt rows of pool findings, or whose `declared_parked` is
        # not a map to reasons: `findings_for` hands both on.
        if not isinstance(raw, dict) or not isinstance(raw.get("run_id"), str) \
                or not isinstance(raw.get("pool"), list) \
                or not all(isinstance(i, str) for i in raw["pool"]) \
                or type(raw.get("human_pending")) is not int \
                or not _prior_attempts_fit(raw) \
                or not _declared_fit(raw) \
                or raw["run_id"] != path.parent.name or raw.get("schema") != SUMMARY_SCHEMA:
            unreadable.append(path.as_posix())
            continue
        found.append(_with_parked_pool(root, raw))
    found.sort(key=lambda s: (str(s.get("completed_utc", "")), s["run_id"]))
    return found, unreadable


def _prior_attempts_fit(raw: dict) -> bool:
    """Whether a summary's `prior_attempts`, absent before it existed, map pool ids to attempts."""
    prior = raw.get("prior_attempts", {})
    return isinstance(prior, dict) and all(
        i in raw["pool"] and _attempt_rows(rows) for i, rows in prior.items())


def _declared_fit(raw: dict) -> bool:
    """Whether a summary's `declared_parked`, absent before it existed, map ids to reasons."""
    said = raw.get("declared_parked", {})
    return isinstance(said, dict) and all(isinstance(why, str) for why in said.values())


def consumed_by(parent: str, summaries) -> str | None:
    """The completed DEFERRED run that took `parent`'s pool, if any."""
    for s in summaries:
        if s.get("mode") == "DEFERRED" and s.get("parent") == parent:
            return s["run_id"]
    return None


def why_not_offered(summary: dict, summaries) -> str | None:
    """Why this run's pool may not be taken by a deferred run; None when it may.

    What the run was (deferred) is checked before its pool: a deferred run's pool is always
    empty, and "nothing was deferred" would hide that it never offers a pass at all. A no-fix
    run is offered one like any other: no-fix forbids editing in its own run, and the deferred
    pass is a separate run started without it.
    """
    if summary.get("mode") == "DEFERRED":
        return "a deferred run never offers a third pass"
    if summary.get("mode") == "FIX":
        return "a fix run defers nothing; what it leaves unfixed stays in its fix queue"
    refused = summary.get(PARKED_REFUSED)
    if refused and not consumed_by(summary["run_id"], summaries):
        return str(refused)
    if not summary.get("pool"):
        return "nothing was deferred"
    child = consumed_by(summary["run_id"], summaries)
    if child:
        return f"deferred run {child} already took this pool"
    return None


def findings_for(root, summary: dict) -> list[dict]:
    """The run's stored L2 objects for exactly its pool ids, in pool order; a finding parked at
    the repair cap also carries `prior_attempts`, the brief of what its fix tried, and one its run
    declared parked at L4 carries `parked_reason`.

    Parsed from bytes, as `record` parsed the file: `json.loads` on bytes accepts a UTF-8
    BOM (Windows PowerShell 5.1 writes one) and on text it does not, and `_store_output`
    copies the accepted file verbatim.
    """
    path = runs_dir(root) / summary["run_id"] / "L2.json"
    try:
        rows = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise LookupError(
            f"run {summary['run_id']} has no readable L2 findings at {path.as_posix()} "
            f"({exc.__class__.__name__}); its run directory is incomplete, so its pool "
            "cannot be loaded"
        ) from exc
    # Only string ids: a hand-edited row whose id is a list would make the dict raise TypeError.
    by_id = {r["id"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)} \
        if isinstance(rows, list) else {}
    missing = [i for i in summary["pool"] if i not in by_id]
    if missing:
        raise LookupError(f"run {summary['run_id']}'s L2 file lacks pool ids {', '.join(missing)}")
    prior = summary.get("prior_attempts", {})
    said = summary.get("declared_parked", {})
    return [{**by_id[i], **({"prior_attempts": prior[i]} if i in prior else {}),
             **({"parked_reason": said[i]} if i in said else {})} for i in summary["pool"]]


@dataclass
class Offer:
    run_id: str
    offered: bool
    recommendation: str | None
    reasons: list[str]
    pool: list[dict]
    counts: dict
    human_pending: int
    commit_reachable: bool
    other_pools: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    #: The run's start fingerprint (the tree its auditors read) and diff base, as its summary
    #: states them: what a deferred pass hands fp-check for the STALE and scope checks.
    base_tree: str | None = None
    base_commit: str | None = None
    #: The run's mode: after a HUNT, a deferred pass asks whether a finding is known upstream,
    #: since a hunt has no diff to scope it by.
    mode: str | None = None

    def to_json(self) -> dict:
        return asdict(self)


def assess(summary: dict, summaries, findings: list[dict], *, commit_reachable: bool,
           unreadable=()) -> Offer:
    """Whether a second pass over this run's pool is offered, and RUN or SKIP with reasons."""
    counts = {p: sum(1 for f in findings if f.get("priority") == p) for p in ("P1", "P2", "P3")}
    pool = [{**{k: f.get(k) for k in ("id", "priority", "file", "line", "claim")},
             **({"parked_reason": f["parked_reason"]} if "parked_reason" in f else {})}
            for f in findings]
    human = int(summary.get("human_pending", 0) or 0)
    others = [s["run_id"] for s in summaries
              if s["run_id"] != summary["run_id"] and why_not_offered(s, summaries) is None]
    notes = [] if commit_reachable else [
        f"the run's commit {summary.get('commit')} is not an ancestor of HEAD: this history "
        "does not hold that run's work (reset, rebased or another branch), so the pass would "
        "verify its findings against code that run did not leave behind"
    ]

    base_tree, base_commit = (summary.get(k) for k in ("base_tree", "base_commit"))

    def offer(offered: bool, rec: str | None, why: str) -> Offer:
        return Offer(summary["run_id"], offered, rec, [why, *notes], pool, counts, human,
                     commit_reachable, others, list(unreadable),
                     base_tree=base_tree if isinstance(base_tree, str) else None,
                     base_commit=base_commit if isinstance(base_commit, str) else None,
                     mode=summary.get("mode") if isinstance(summary.get("mode"), str) else None)

    why_not = why_not_offered(summary, summaries)
    if why_not:
        return offer(False, None, why_not)
    if human > 0:
        return offer(True, "SKIP",
                     f"{human} finding(s) from this run await a human decision; settle them first")
    if counts["P1"]:
        return offer(True, "RUN", f"the pool holds {counts['P1']} P1 finding(s)")
    if counts["P2"]:
        return offer(True, "RUN", f"the pool holds {counts['P2']} P2 finding(s)")
    if counts["P3"] >= DEFERRED_MIN_P3:
        return offer(True, "RUN", f"{counts['P3']} P3 findings, at or above the threshold of "
                                  f"{DEFERRED_MIN_P3}")
    return offer(True, "SKIP", f"{counts['P3']} P3 finding(s), below the threshold of "
                               f"{DEFERRED_MIN_P3}: a deferred run costs at least four agent "
                               f"passes ({_FIXED_COST}) whatever its size")
