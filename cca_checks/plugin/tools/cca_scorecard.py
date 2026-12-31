#!/usr/bin/env python3
"""CCA auditor scorecard — the statistical-filtering layer (ported from AIDE's
three-layer anti-reward-hacking defence: prompt rules, hard-coded guards, then
statistical filtering).

Reads a disposition ledger (`.claude/audits/AUDITOR_SCORECARD.jsonl`) and decides,
per `(auditor, category)` cell, whether that cell's future findings need EXTRA
verification.

SAFETY PROPERTY — structural, not advisory
------------------------------------------
This module can only ever ADD scrutiny. `Report` has no field capable of
expressing a drop/suppress/exclude decision, and no threshold configuration
produces one. A rarely-right auditor can still be the only one to catch the one
real Critical, so filtering by base rate would Goodhart the auditors — *a
suppression rate is not a score*. `test_never_emits_a_drop` pins this so the
property cannot regress into the code later.

Why this is code and not prose: a statistic an LLM eyeballs from a markdown table
is not a measurement. The n<10 guard in particular has to be enforced mechanically
— it is the whole thing standing between "precision 0.0" and "precision 0.0 on a
sample of one".
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_LEDGER = Path(".claude/audits/AUDITOR_SCORECARD.jsonl")

N_MIN = 10          # below this a cell is `learning` — never routed, never flagged
P_ROUTE = 0.50      # precision under this ⇒ raise verification (routing must be ON)
P_REVIEW = 0.40     # precision under this ⇒ surface for human prompt-review
YIELD_MIN = 15      # disposed findings before a zero-CONFIRMED auditor is flagged
WINDOW_DAYS = 90

# Only these two verdicts are a judgement the auditor can be right or wrong about.
# UNCERTAIN and DUPLICATE are excluded from the denominator: neither is a wrong call.
_SCORED = ("CONFIRMED", "FALSE_POSITIVE")


@dataclass(frozen=True)
class Cell:
    auditor: str
    category: str
    confirmed: int
    false_positive: int

    @property
    def n(self) -> int:
        return self.confirmed + self.false_positive

    @property
    def precision(self) -> float | None:
        return None if self.n == 0 else self.confirmed / self.n

    @property
    def learning(self) -> bool:
        return self.n < N_MIN

    @property
    def key(self) -> str:
        return f"{self.auditor}/{self.category}"


@dataclass
class Report:
    """The complete decision surface. Note what is absent: there is no `drop`,
    `suppress`, `exclude` or `demote` field, and nothing downstream can synthesise
    one from what is here."""

    cells: list[Cell] = field(default_factory=list)
    route_up: list[str] = field(default_factory=list)   # ADD verification to these
    review: list[str] = field(default_factory=list)     # surface to a human
    yield_flags: list[str] = field(default_factory=list)
    routing_enabled: bool = False
    rows_scored: int = 0
    rows_skipped_outcome: int = 0
    rows_skipped_malformed: int = 0
    rows_skipped_reverified: int = 0

    @property
    def ready_cells(self) -> list[Cell]:
        return [c for c in self.cells if not c.learning]

    def summary_line(self) -> str:
        return (
            f"Scorecard: {len(self.ready_cells)} cells >={N_MIN}n | "
            f"routed-up: {', '.join(self.route_up) or 'none'} | "
            f"review: {', '.join(self.review) or 'none'} | "
            f"routing={'on' if self.routing_enabled else 'off'}"
        )


def _parse_ts(raw: str) -> datetime:
    ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    # Every writer stamps UTC; a stamp without an offset is read as UTC, not dropped as
    # malformed (a naive time cannot be compared with the aware cutoff).
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _run_and_finding(row: dict) -> tuple[str, str | None] | None:
    run_id, finding = row.get("run_id"), row.get("finding_id")
    if run_id is None or str(run_id) == "":
        return None
    return str(run_id), finding if isinstance(finding, str) and finding else None


def withdrawn(rows: list[dict]) -> set[int]:
    """The indexes of the rows, in ledger order, that a later correction withdrew.

    The rule of `cca_checks.disposition_ledger.withdrawn`, which this file cannot import because
    it is installed alone. `tests/test_ledger_corrections.py` holds the two together.
    """
    gone: set[int] = set()
    standing: dict[tuple[str, str | None], list[int]] = {}
    for index, row in enumerate(rows):
        key = _run_and_finding(row)
        if key is None:
            continue
        why = row.get("corrects")
        if isinstance(why, str) and why.strip() and ("verdict" in row or not any(
                k in row for k in ("result", "outcome", "architect_verdict"))):
            gone.update(standing.pop(key, []))
        if "verdict" in row:
            standing.setdefault(key, []).append(index)
    return gone


def _parsed(ledger: Path) -> list[dict | None]:
    """The rows of the ledger, None for a malformed line."""
    # utf-8-sig, like the pipeline's own ledger reader: a ledger created by Windows PowerShell
    # 5.1 starts with a BOM, which would make its first row malformed here only. A byte that is
    # not UTF-8 is replaced, as there.
    rows: list[dict | None] = []
    for line in ledger.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            row = None
        rows.append(row if isinstance(row, dict) else None)
    return rows


def load_rows(ledger: Path, now: datetime, window_days: int = WINDOW_DAYS):
    """Yield (row, kind) where kind is 'scored' | 'outcome' | 'malformed'.

    A malformed row is reported, never silently discarded — a corrupted ledger must
    not render identically to a clean one. A row that a later correction withdrew is not
    yielded: corrections are applied over the whole file, and only then the window.
    """
    if not ledger.exists():
        return
    cutoff = now - timedelta(days=window_days)
    rows = _parsed(ledger)
    gone = withdrawn([row or {} for row in rows])
    for index, row in enumerate(rows):
        if row is None:
            yield None, "malformed"
            continue
        if index in gone:
            continue
        if "verdict" not in row:
            yield row, "outcome"          # back-filled fix outcome, not a judgement
            continue
        try:
            if _parse_ts(row["ts"]) < cutoff:
                continue
            auditor = row["auditor"]
            category = row["category"]
            finding_id = row.get("finding_id")  # build() keys on it; a list there is malformed
            if (not isinstance(auditor, str) or not isinstance(category, str)
                    or not isinstance(finding_id, (str, type(None)))):
                raise TypeError
        except (KeyError, TypeError, ValueError):
            yield None, "malformed"
            continue
        yield row, "scored"


def _parent_run(ledger: Path, run_id: str) -> str | None:
    """The run a deferred run took its pool from: its runs/<id>/summary.json once it closed,
    else the open run state beside the ledger (its own Step 2.6 scores before it closes).
    "" when a record says the run has no parent; None when nothing records the run."""
    for path in (ledger.parent / "runs" / run_id / "summary.json",
                 ledger.parent / "run-state.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or (path.name == "run-state.json"
                                            and record.get("run_id") != run_id):
            continue
        parent = record.get("parent")
        return parent if isinstance(parent, str) else ""  # recorded: not a deferred run
    return None  # nothing recorded


def _pool_run(row: dict, ledger: Path, parents: dict[str, str | None]) -> str | None:
    """The run whose findings the row's run re-verified, falsy when none; `parents` keeps each
    run's `_parent_run`."""
    run_id = str(row.get("run_id"))
    if run_id not in parents:
        parents[run_id] = _parent_run(ledger, run_id)
    # The row's own parent_run_id (Step D.4) is hand-written and unchecked, so it is used
    # only where the tool recorded no parent: a deferred run that was aborted leaves
    # neither a summary nor a run state. A row naming its own run is ignored.
    parent = parents[run_id]
    if parent is None and row.get("parent_run_id") != run_id:
        claimed = row.get("parent_run_id")
        parent = claimed if isinstance(claimed, str) else None
    return parent


def build(ledger: Path = DEFAULT_LEDGER, now: datetime | None = None,
          routing: bool = False, window_days: int = WINDOW_DAYS) -> Report:
    now = now or datetime.now(timezone.utc)
    rep = Report(routing_enabled=routing)
    tally: dict[tuple[str, str], Counter] = defaultdict(Counter)
    per_auditor: dict[str, Counter] = defaultdict(Counter)

    loaded = list(load_rows(ledger, now, window_days))
    judged = {(str(row.get("run_id")), row.get("finding_id")) for row, kind in loaded
              if kind == "scored" and row is not None and row["verdict"] in _SCORED}
    parents: dict[str, str | None] = {}
    for row, kind in loaded:
        if kind == "malformed":
            rep.rows_skipped_malformed += 1
            continue
        if kind == "outcome":
            rep.rows_skipped_outcome += 1
            continue
        if row is None:
            rep.rows_skipped_malformed += 1
            continue
        parent = _pool_run(row, ledger, parents)
        if parent and (parent, row.get("finding_id")) in judged:
            # A deferred pass re-verifying a finding its parent run already judged (one
            # confirmed, then deferred at L3): one finding counts once, by its first verdict.
            rep.rows_skipped_reverified += 1
            continue
        rep.rows_scored += 1
        verdict = row["verdict"]
        if verdict != "STALE":
            # STALE: the code moved on after a run deferred the finding; that says nothing
            # about whether the auditor was right, so it is not a disposition.
            per_auditor[row["auditor"]]["disposed"] += 1
        if verdict == "CONFIRMED":
            per_auditor[row["auditor"]]["confirmed"] += 1
        if verdict in _SCORED:
            tally[(row["auditor"], row["category"])][verdict] += 1

    for (auditor, category), c in sorted(tally.items()):
        cell = Cell(auditor, category, c["CONFIRMED"], c["FALSE_POSITIVE"])
        rep.cells.append(cell)
        if cell.learning:
            continue                      # the n<X guard: no action on a noisy estimate
        assert cell.precision is not None
        if routing and cell.precision < P_ROUTE:
            rep.route_up.append(cell.key)
        if cell.precision < P_REVIEW:
            rep.review.append(cell.key)

    for auditor, c in sorted(per_auditor.items()):
        if c["disposed"] >= YIELD_MIN and c["confirmed"] == 0:
            rep.yield_flags.append(auditor)
    return rep


def render(rep: Report) -> str:
    out = [f"{'auditor/category':<46} {'n':>3} {'prec':>6}  state"]
    for c in rep.cells:
        if c.learning:
            out.append(f"{c.key:<46} {c.n:>3} {'  -  ':>6}  learning ({c.n}/{N_MIN})")
        else:
            tags = []
            if c.key in rep.route_up:
                tags.append("ROUTE-UP")
            if c.key in rep.review:
                tags.append("REVIEW")
            out.append(f"{c.key:<46} {c.n:>3} {c.precision:>6.2f}  ready {' '.join(tags)}")
    if not rep.cells:
        out.append("(ledger empty — no dispositions recorded yet)")
    out.append("")
    out.append(rep.summary_line())
    if rep.yield_flags:
        out.append(f"  yield-flag (>={YIELD_MIN} disposed, 0 CONFIRMED): "
                   f"{', '.join(rep.yield_flags)}")
    if rep.rows_skipped_malformed:
        out.append(f"  WARNING: {rep.rows_skipped_malformed} malformed ledger row(s) "
                   f"skipped — the statistic is computed on an incomplete sample")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """Run the tool; `argv` defaults to `sys.argv[1:]`, as a standalone script reads it.

    `python -m cca_checks scorecard|tautology ...` passes its remaining arguments here,
    so the pipeline runs the copy inside the installed package, never a stale one in a
    project's `.claude/tools/`.
    """
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    ap.add_argument("--routing", choices=("on", "off"), default="off",
                    help="ON lets low-precision cells RAISE verification. Never drops.")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--record", action="store_true", help="record L2.6 in the open CCA run")
    a = ap.parse_args(argv)
    rep = build(a.ledger, routing=(a.routing == "on"))
    if a.json:
        print(json.dumps({
            "route_up": rep.route_up, "review": rep.review,
            "yield_flags": rep.yield_flags, "routing": rep.routing_enabled,
            "rows_scored": rep.rows_scored,
            "rows_malformed": rep.rows_skipped_malformed,
            "cells": [{"auditor": c.auditor, "category": c.category, "n": c.n,
                       "precision": c.precision, "learning": c.learning}
                      for c in rep.cells],
        }, indent=2))
    else:
        print(render(rep))
    if a.record:
        try:
            from cca_checks import run_record
        except ImportError:
            print("cannot record L2.6: cca_checks is not importable here "
                  "(pip install cca-audit)", file=sys.stderr)
            return 3
        try:
            run_record.record(
                "L2.6", detail=f"{len(rep.cells)} cells scored, {rep.rows_scored} rows",
                source="tool",
            )
        except ValueError as exc:
            print(f"cannot record L2.6: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
