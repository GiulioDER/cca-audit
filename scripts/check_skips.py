"""Compare the tests a pytest run skipped with the exact set this platform may skip.

A test that skips because a tool is missing from the runner looks the same as a pass in a
green job. `tests/expected_skips.json` lists, per `sys.platform`, every test that may skip
and why. A skip outside the list fails, and so does a listed test that did not skip, so the
list cannot go stale.

    pytest -q --junitxml=report.xml
    python scripts/check_skips.py report.xml [more reports of the same run] [--platform linux]
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

EXPECTED = Path(__file__).resolve().parents[1] / "tests" / "expected_skips.json"


def skipped(report: Path) -> dict[str, str]:
    """Test id to skip reason. A module skipped at import has no class, only its name."""
    found = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        for skip in case.findall("skipped"):
            if skip.get("type") == "pytest.skip":
                name = "::".join(p for p in (case.get("classname"), case.get("name")) if p)
                found[name] = skip.get("message") or ""
    return found


def problems(actual: dict[str, str], expected: dict[str, str]) -> list[str]:
    return (
        [f"skipped but not listed: {t} ({actual[t]})" for t in sorted(actual.keys() - expected)]
        + [f"listed but not skipped: {t}" for t in sorted(expected.keys() - actual)]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--platform", default=sys.platform)
    args = parser.parse_args(argv)
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))[args.platform]
    actual = {test: why for report in args.reports for test, why in skipped(report).items()}
    found = problems(actual, expected)
    print(f"{len(actual)} skipped, {len(expected)} expected on {args.platform}")
    for line in found:
        print(f"  {line}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
