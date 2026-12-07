"""Step 0.5's domain flags, computed the same way on every run.

The flags decide which domain auditors L1 dispatches and, through HIGH_STAKES, the tier. When
the orchestrator judged them from the prompt's lists, four DEEP hunts of one unchanged file
dispatched the STAKES scope in three runs and not in the fourth (recall-lab
`research/cca-convergence`, 2026-12-07). This module applies the lists of audit-fix.md Step 0.5
mechanically: path patterns on every file, and the content patterns on the text the run audits
(the whole file in a hunt, the diff otherwise, and an untracked file whole). The orchestrator may
raise a flag this leaves clear, with a stated reason, and never clears one it sets.
"""

from __future__ import annotations

import fnmatch
import pathlib
import re
import subprocess

FLAGS = ("RUN_STAKES", "RUN_NUM", "RUN_DAT", "RUN_DEP", "RUN_DEPLOY")

HIGH_STAKES_PATHS = ("*payment*", "*billing*", "*money*", "*fund*", "*transfer*", "*order*",
                     "*checkout*", "*auth*", "*permission*", "*risk*", "*delete*", "*destroy*",
                     "*migrat*")
DATA_PATHS = ("*migrations/*", "*migrat*", "*.sql", "*schema*", "*serializ*")
DEP_PATHS = ("requirements*.txt", "pyproject.toml", "setup.py", "setup.cfg", "pipfile",
             "pipfile.lock", "poetry.lock", "uv.lock", "package.json", "package-lock.json",
             "yarn.lock", "pnpm-lock.yaml", "go.mod", "go.sum", "cargo.toml", "cargo.lock")
DEPLOY_PATHS = DEP_PATHS + ("*migrations/*", "*migrat*", "*.service", "*.timer", "*.socket",
                            "*dockerfile*", "*docker-compose*", "*compose.y*ml", "*deploy*",
                            "*release*", ".github/workflows/*")

STAKES_WORDS = re.compile(
    r"(?i)\b(transfer|withdraw|deposit|payout|refund|charge|settle|execute|submit|sign|approve|"
    r"grant|revoke|drop|truncate|delete|destroy|purge)\b")
#: Access control is high stakes too: code that binds an object to a tenant, identity or
#: principal decides who reaches what. In seven seeded hunts of one file (recall-lab, 2026-12-07)
#: a dropped tenant check was raised in 3 of 3 runs that dispatched STAKES or DAT and 2 of 4 that
#: did not, each time by the security auditor alone. "identity" is left out: alone it names
#: embedder and object identities as often as principals (RE-call `recall/embeddings.py`).
ACCESS_WORDS = re.compile(
    r"(?i)\b(tenant|principal|authori[sz]\w*|permission|acl|rbac|impersonat\w*)"
    r"(?:s|_\w+)?\b")
NUM_WORDS = re.compile(
    r"(?i)\b(price|qty|quantity|amount|notional|balance|rate|ratio|pct|percent|bps|decimal|"
    r"round|floor|ceil|scale|convert)\b")
DAT_WORDS = re.compile(
    r"(?i)\b(CREATE TABLE|ALTER TABLE|GRANT|INSERT INTO|UPDATE .* SET|migration)\b")
DB_CLIENT = re.compile(
    r"(?m)^\s*(?:import|from)\s+(psycopg2?|asyncpg|sqlite3|sqlalchemy|pymysql|mysql\.connector|"
    r"peewee|pymongo|redis|django\.db)\b"
    r"""|(?:require\(|from\s+)['"](pg|mysql2?|sqlite3|knex|sequelize|typeorm|mongoose|"""
    r"""@prisma/client)['"]""")

#: Path patterns per flag. A high-stakes path is a numeric path too (Step 0.5:
#: NUMERIC_PATHS = HIGH_STAKES_PATHS + any file doing non-trivial arithmetic).
_PATHS = {"RUN_STAKES": HIGH_STAKES_PATHS, "RUN_NUM": HIGH_STAKES_PATHS,
          "RUN_DAT": DATA_PATHS, "RUN_DEP": DEP_PATHS, "RUN_DEPLOY": DEPLOY_PATHS}
_CONTENT = {"RUN_STAKES": (STAKES_WORDS, ACCESS_WORDS), "RUN_NUM": (NUM_WORDS,),
            "RUN_DAT": (DAT_WORDS, DB_CLIENT)}


class DomainsError(ValueError):
    """The text to scan could not be read."""


def _git(root: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise DomainsError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def _path_hit(path: str, patterns: tuple[str, ...]) -> str | None:
    lowered = path.lower()
    name = lowered.rsplit("/", 1)[-1]
    return next((p for p in patterns if fnmatch.fnmatch(lowered, p) or fnmatch.fnmatch(name, p)),
                None)


def _content_hit(text: str) -> dict[str, str]:
    """The first match per content flag in `text`, as `line N: 'word'`."""
    hits: dict[str, str] = {}
    for flag, patterns in _CONTENT.items():
        for pattern in patterns:
            found = pattern.search(text)
            if found:
                line = text.count("\n", 0, found.start()) + 1
                hits[flag] = f"line {line}: {found.group(0).strip()!r}"
                break
    return hits


def _texts(root: pathlib.Path, paths: list[str], diff: str | None) -> dict[str, tuple[str, str]]:
    """Each audited path, with the text its content flags are read from and what that text is
    (`file`, or `diff` for a changed tracked file; an untracked file is read whole)."""
    if diff is None:
        if not paths:
            raise DomainsError("name the files to scan, or pass --diff REV")
        texts = {}
        for path in paths:
            file = root / path
            if not file.is_file():
                raise DomainsError(f"{path} is not a file under {root}")
            texts[path] = (file.read_text(encoding="utf-8", errors="replace"), "file")
        return texts
    changed = _git(root, "diff", "--name-only", "-z", diff, "--", *paths).split("\0")
    texts = {path: (_git(root, "diff", diff, "--", path), "diff") for path in changed if path}
    untracked = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *paths)
    for path in filter(None, untracked.split("\0")):
        texts[path] = ((root / path).read_text(encoding="utf-8", errors="replace"), "file")
    return texts


def detect(root: str | pathlib.Path, paths: list[str], diff: str | None = None) -> dict:
    """The five Step 0.5 flags for `paths` (or, with `diff`, for what `git diff <diff>` changes
    under them), each with the hits that set it."""
    root = pathlib.Path(root)
    texts = _texts(root, [p.replace("\\", "/") for p in paths], diff)
    hits: dict[str, list[str]] = {flag: [] for flag in FLAGS}
    for path, (text, kind) in sorted(texts.items()):
        for flag, patterns in _PATHS.items():
            pattern = _path_hit(path, patterns)
            if pattern:
                hits[flag].append(f"{path}: path matches {pattern}")
        for flag, where in _content_hit(text).items():
            hits[flag].append(f"{path} {kind} {where}")
    return {**{flag: bool(hits[flag]) for flag in FLAGS}, "hits": hits,
            "source": f"diff {diff}" if diff is not None else "files", "files": sorted(texts)}
