"""Report code under `cca_checks/` and `scripts/` that nothing in the repository uses.

vulture reads the tests too, so a use there counts, but nothing is reported about them:
pytest finds tests and fixtures by name, which vulture cannot see. A name used only from
outside the tree is listed in ALLOWED with who uses it, and an entry that vulture no longer
reports fails, so the list cannot go stale.

    python scripts/check_dead_code.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from vulture import Vulture

ROOT = Path(__file__).resolve().parents[1]
REPORTED = ("cca_checks", "scripts")

ALLOWED = {
    "cca_settings": "imported by the property files an auditor generates",
    "commenters": "read by shlex",
    "mtime": "read by tarfile",
    "newurl": "a parameter urllib passes to redirect_request",
    "redirect_request": "called by urllib",
    "stray": "printed by the bugs command line through dataclasses.asdict",
    "unregister": "called by name, through pipeline_state._registry",
    "whitespace_split": "read by shlex",
}


def unused(root: Path) -> list[tuple[str, str]]:
    """(name, report line) for each unused item in REPORTED, leaving out its test files."""
    vulture = Vulture()
    vulture.scavenge([root / part for part in (*REPORTED, "tests")], exclude=["*/fixtures/*"])
    found = []
    for item in vulture.get_unused_code():
        path = Path(item.filename).resolve().relative_to(root.resolve())
        if path.parts[0] in REPORTED and not path.name.startswith("test_"):
            where = f"{path.as_posix()}:{item.first_lineno}"
            found.append((str(item.name), f"{where}: {item.message}"))
    return found


def main() -> int:
    found = unused(ROOT)
    lines = [line for name, line in found if name not in ALLOWED]
    lines += [f"ALLOWED names `{name}`, which is no longer reported; remove the entry"
              for name in sorted(ALLOWED.keys() - {name for name, _ in found})]
    print("\n".join(lines) or "no dead code")
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
