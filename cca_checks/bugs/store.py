"""Append rows to the ledger and write one memo per new row.

Append-only: a row whose id is already in the ledger is not written again, and an
existing memo is never overwritten, so a second run changes nothing and a note added
by hand survives. A correction is a new row naming the one it supersedes. The one
sanctioned overwrite of memos is `rerender_all`, which never writes the ledger.

A bug line keeps its historical shape (`BugRow.to_json`, keyed by `bug_id`); every other
kind is stored as its record (keyed by `id`), see `records.ledger_line`.

`caused_by` derived after a row was written (`bugs backfill-caused-by`) never amends the row:
it is appended to a second append-only log, `caused_by.jsonl`, beside the ledger. A row's
effective `caused_by` is its own when non-empty, else the last annotation for its id, and every
reader takes it from `effective_caused_by`.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import anchor_log, class_log
from .model import BugRow, memo_filename
from .records import (
    Row,
    ledger_line,
    no_nul,
    one_line,
    render_memo,
    row_from_ledger,
)

LEDGER = "bugs.jsonl"
MEMOS = "memos"
ANNOTATIONS = "caused_by.jsonl"


def bugs_dir() -> Path:
    env = os.environ.get("CCA_BUGS_DIR")
    return Path(env) if env else Path.home() / ".claude" / "cca-bugs"


def existing_ids(ledger: Path) -> set[str]:
    if not ledger.exists():
        return set()
    ids: set[str] = set()
    # errors="replace": a line torn inside a multibyte character fails to parse and is
    # skipped like any other torn line, instead of stopping every later write.
    for line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            value = json.loads(line)
            ids.add(value["bug_id"] if "bug_id" in value else value["id"])
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
    return ids


def bug_rows(ledger: Path) -> list[BugRow]:
    """Every bug row with effective caused_by and recovered anchors; unreadable rows are skipped.

    Neither derived field changes an authored ledger line.
    """
    if not ledger.exists():
        return []
    annotations = caused_by_annotations(ledger.parent)
    recovered = anchor_log.read(ledger.parent)
    rows = []
    # errors="replace", as in existing_ids: a line torn inside a multibyte character is
    # skipped like any other unparseable line instead of stopping resolve, relink and unlinked.
    for line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            value = json.loads(line)
            if value.get("kind", "bug") == "bug":
                row = with_effective_caused_by(BugRow.from_json(value), annotations)
                rows.append(anchor_log.apply(row, recovered))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    by_id = anchor_log.inherit_rows({r.bug_id: r for r in rows})
    out = []
    for row in rows:
        inherited = by_id.get(row.bug_id)
        out.append(inherited if isinstance(inherited, BugRow) else row)
    return out


def caused_by_annotations(root: Path) -> dict[str, list[str]]:
    """bug_id to the caused_by of its LAST annotation in `caused_by.jsonl` under `root`.

    A line that does not read, or that is not an object with a string `bug_id` and a list of
    string `caused_by`, is skipped: a line torn by an interrupted append is never misread.
    """
    path = root / ANNOTATIONS
    if not path.exists():
        return {}
    out: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(value, dict):
            continue
        bug_id, causes = value.get("bug_id"), value.get("caused_by")
        if (isinstance(bug_id, str) and isinstance(causes, list)
                and all(isinstance(c, str) for c in causes)):
            out[bug_id] = list(causes)
    return out


def effective_caused_by(bug_id: str, own: list[str] | None,
                        annotations: dict[str, list[str]]) -> list[str]:
    """The row's own caused_by when non-empty (forward rows, from run_facts.json), else its last
    annotation, else empty. The one place this is decided."""
    if own:
        return list(own)
    return list(annotations.get(bug_id, []))


def with_effective_caused_by(row: Row, annotations: dict[str, list[str]]) -> Row:
    """`row` with its effective caused_by; a kind other than bug is returned as it is."""
    if not isinstance(row, BugRow):
        return row
    effective = effective_caused_by(row.bug_id, row.caused_by, annotations)
    return row if effective == row.caused_by else replace(row, caused_by=effective)


def append_annotations(root: Path, annotations: Sequence[dict]) -> int:
    """Append each annotation to `caused_by.jsonl` under `root` as one line; never rewrites.

    No lock, on purpose. The file is append-only like the ledger, and each line goes out in a
    single unbuffered write in append mode, so an appender never overwrites another's line.
    Its only writer is `bugs backfill-caused-by`, run by hand: two runs at once can at worst
    append the same derived list twice, which reads the same because the last line wins, and a
    line torn by a crash fails to parse and is skipped by `caused_by_annotations` (a newline is
    written first so the next line does not join it).
    """
    if not annotations:
        return 0
    path = root / ANNOTATIONS
    torn = False
    if path.exists() and path.stat().st_size:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            torn = fh.read(1) != b"\n"
    with path.open("ab", buffering=0) as fh:
        if torn:
            fh.write(b"\n")
        for annotation in annotations:
            line = one_line(json.dumps(no_nul(annotation), ensure_ascii=False,
                                       sort_keys=True)) + "\n"
            fh.write(line.encode("utf-8"))
    return len(annotations)


@contextlib.contextmanager
def _ledger_lock(root: Path) -> Iterator[None]:
    """Hold an exclusive lock on `bugs.jsonl.lock` beside the ledger.

    `write` reads the ids already present and then appends. Its writers (session close, the
    hourly resolve, record-unlinked, relink, Claude Code and Codex) can overlap, and without
    the lock each misses the other's ids and the append-only ledger keeps both copies.
    """
    with (root / (LEDGER + ".lock")).open("a+b") as fh:
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)  # retries for about 10 s, then raises
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def write(rows: Sequence[Row], root: Path, modified: str) -> tuple[int, int]:
    memos = root / MEMOS
    memos.mkdir(parents=True, exist_ok=True)
    with _ledger_lock(root):
        return _write_locked(rows, root, memos, modified)


def _write_locked(rows: Sequence[Row], root: Path, memos: Path,
                  modified: str) -> tuple[int, int]:
    ledger = root / LEDGER
    if ledger.exists() and ledger.stat().st_size:
        with ledger.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            torn = fh.read(1) != b"\n"
        if torn:  # an interrupted append left half a line; the next row must not join it
            with ledger.open("ab") as fh:
                fh.write(b"\n")
    have = existing_ids(ledger)
    added = written = 0
    with ledger.open("a", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            row = no_nul(row)  # before the id: a finding id is model output too
            if row.id in have:
                continue
            # one_line: every reader of the ledger splits it with splitlines().
            fh.write(one_line(json.dumps(ledger_line(row), ensure_ascii=False,
                                         sort_keys=True)) + "\n")
            have.add(row.id)
            added += 1
            memo = memos / memo_filename(row.id)
            if not memo.exists():
                memo.write_text(render_memo(row, modified=modified), encoding="utf-8",
                                newline="\n")
                written += 1
    return added, written


@dataclass
class RerenderReport:
    rendered: int = 0
    # "line N: reason" for each ledger line that could not be read; its memo is untouched.
    skipped: list[str] = field(default_factory=list)
    # Memo files with no ledger row. Reported, never deleted.
    stray: list[str] = field(default_factory=list)


def read_ledger(root: Path) -> tuple[dict[str, Row], list[str]]:
    """Every row of the ledger under `root` by id, and "line N: reason" for each unreadable line.

    The first line of an id wins, as in `existing_ids`. Lines are split on LF only, so a
    line separator inside a value written before `one_line` existed cannot split a row. A bug
    row carries its effective caused_by (`effective_caused_by`), so `to_record`, its memo
    and the round-trip check all see a back-filled edge. Recovered anchors from `anchors.jsonl`
    are projected through `anchor_log.apply`; authored anchors always take precedence. A row
    with no class takes one from `defect_classes.jsonl` (`class_log.apply`).
    """
    ledger = root / LEDGER
    annotations = caused_by_annotations(root)
    recovered = anchor_log.read(root)
    classes = class_log.read(root)
    lines = ledger.read_text(encoding="utf-8").split("\n") if ledger.exists() else []
    rows: dict[str, Row] = {}
    skipped: list[str] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = row_from_ledger(json.loads(line))
            row_id = row.id
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            skipped.append(f"line {number}: {type(exc).__name__}: {exc}")
            continue
        effective = with_effective_caused_by(row, annotations)
        rows.setdefault(row_id, class_log.apply(anchor_log.apply(effective, recovered), classes))
    return anchor_log.inherit_rows(rows), skipped


def rerender_all(root: Path, modified: str) -> RerenderReport:
    """Rewrite every memo under `root` from its ledger row. The ledger is only read.

    This is the one sanctioned overwrite of memos (`write` never overwrites one): the
    ledger is the system of record, and a memo is a rendering of it.
    """
    rows, skipped = read_ledger(root)
    report = RerenderReport(skipped=skipped)
    memos = root / MEMOS
    memos.mkdir(parents=True, exist_ok=True)
    known: set[str] = set()
    for row in rows.values():
        # A line written before no_nul existed may hold U+0000; its memo, and so its name,
        # must not. roundtrip-check then reports that row changed rather than missing.
        clean = no_nul(row)
        target = memos / memo_filename(clean.id)
        known.add(target.name)
        tmp = target.with_name(f".tmp-{target.name}-{os.getpid()}")
        tmp.write_text(render_memo(clean, modified=modified), encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        report.rendered += 1
    report.stray = sorted(p.name for p in memos.glob("*.md") if p.name not in known)
    return report
