"""Which rows of the disposition ledger are in force.

`.claude/audits/AUDITOR_SCORECARD.jsonl` is append-only, so a wrong verdict row is corrected by a
later row and stays in the file. Every reader of verdict rows applies the rule of this module.
`plugin/tools/cca_scorecard.py` carries its own copy of `withdrawn`, because it is installed alone.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

HOW_TO_CORRECT = (
    "Never edit or delete a row. To correct one, append a complete row with this run's run_id, "
    'the same finding_id, the right verdict and "corrects": "<why>": it replaces every earlier '
    "verdict row this run has for that finding_id. To only withdraw them, append run_id, "
    'finding_id and "corrects", and leave the "verdict" key out. When the finding_id itself is '
    "wrong or missing, withdraw every row under it, then append a complete row for each finding "
    "those rows were for. finding_id is the id the wrong row gives, even one L2 does not hold; "
    "null stands for every row whose finding_id is missing, empty or not a string (Step 2.5b)"
)

#: A row with one of these and no verdict reports what became of a fix, and corrects nothing.
_OUTCOME_KEYS = ("result", "outcome", "architect_verdict")


def _run(row: dict) -> str | None:
    run_id = row.get("run_id")
    return None if run_id is None or str(run_id) == "" else str(run_id)


def _corrects(row: dict) -> bool:
    why = row.get("corrects")
    return isinstance(why, str) and bool(why.strip()) and (
        "verdict" in row or not any(k in row for k in _OUTCOME_KEYS))


def finding_of(row: dict) -> str | None:
    """The finding a row names; None for a finding_id that is missing, empty or not a string."""
    finding = row.get("finding_id")
    return finding if isinstance(finding, str) and finding else None


def withdrawn(rows: list[dict]) -> set[int]:
    """The indexes of the rows, in ledger order, that a later correction withdrew.

    A correction is a row of a run with a `corrects` that is not blank and, when it has no
    `verdict` key, no key of an outcome. It withdraws every earlier row with a `verdict` key of the
    same run and finding, and is itself in force when it has that key, until a later correction
    withdraws it too.
    """
    gone: set[int] = set()
    standing: dict[tuple[str, str | None], list[int]] = {}
    for index, row in enumerate(rows):
        run = _run(row)
        if run is None:
            continue
        key = run, finding_of(row)
        if _corrects(row):
            gone.update(standing.pop(key, []))
        if "verdict" in row:
            standing.setdefault(key, []).append(index)
    return gone


def in_force(rows: list[dict]) -> list[dict]:
    """`rows` in their order, without the withdrawn ones."""
    gone = withdrawn(rows)
    return [row for index, row in enumerate(rows) if index not in gone]


def row_key(row: dict) -> str:
    """The same text for the same row, to compare rows across copies of a ledger."""
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def counts(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """How often one copy of a ledger holds each verdict row, and how often it withdrew it."""
    gone = withdrawn(rows)
    held: dict[str, tuple[int, int]] = {}
    for index, row in enumerate(rows):
        if "verdict" in row:
            written, out = held.get(row_key(row), (0, 0))
            held[row_key(row)] = written + 1, out + (index in gone)
    return held


def gone_from(copies: Iterable[dict[str, tuple[int, int]]]) -> set[str]:
    """The `row_key` of each verdict row withdrawn as often as written, from the `counts` of copies.

    Copies are earlier and later states of the same appended rows, so the most a copy holds is what
    the latest one holds. They are never added up: one ledger can be read twice.
    """
    most: dict[str, tuple[int, int]] = {}
    for copy in copies:
        for key, (written, out) in copy.items():
            held = most.get(key, (0, 0))
            most[key] = max(held[0], written), max(held[1], out)
    return {key for key, (written, out) in most.items() if out >= written}
