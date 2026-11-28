"""`docs/feature-map.md` has one row for every item the code defines, and each row's files exist.

The inventory comes from the code, never from the map: the subcommands of both command
lines, the claim types the language backends declare, the agent files, and the layers
`pipeline_state` records. A map that only grows by hand goes stale in silence; this test
makes a new command, claim type, auditor or layer without a row fail CI.

Red proof, 2026-11-28, each a mutation restored after:
- `"L9"` appended to `cca_checks.pipeline_state.LAYERS`: `test_every_item_has_exactly_one_row`
  failed on its first assertion, "Pipeline layers: no row for ['L9']".
- The `repro` row's test cell changed to `tests/test_repro_gone.py`:
  `test_every_named_file_exists` failed on its assertion, listing that path.
"""

import argparse
import re
from pathlib import Path

import pytest

from cca_checks import __main__ as cca_main
from cca_checks import languages, pipeline_state
from cca_checks.plugin import cli as plugin_cli

_ROOT = Path(__file__).resolve().parents[1]
_MAP = _ROOT / "docs" / "feature-map.md"


def _sections() -> dict[str, list[list[str]]]:
    """Each `## ` heading's table rows, as cells, skipping the header and rule rows."""
    sections: dict[str, list[list[str]]] = {}
    current = None
    for line in _MAP.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = sections.setdefault(line[3:].strip(), [])
        elif current is not None and line.startswith("| `"):
            current.append([c.strip() for c in line.strip().strip("|").split("|")])
    return sections


def _cca_checks_commands(capsys) -> set[str]:
    with pytest.raises(SystemExit):
        cca_main.main(["--help"])
    choices = re.search(r"\{([a-z,-]+)\}", capsys.readouterr().out)
    assert choices, "`python -m cca_checks --help` no longer lists its subcommands in braces"
    return set(choices.group(1).split(","))


def _installer_commands() -> set[str]:
    parser = plugin_cli._build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices)


def _inventory(capsys) -> dict[str, set[str]]:
    agents = _ROOT / "cca_checks" / "plugin" / "agents"
    return {
        "Commands of `cca-audit`": _installer_commands(),
        "Commands of `python -m cca_checks`": _cca_checks_commands(capsys),
        "Claim types": {ct for b in languages.BACKENDS for ct in b.claim_types},
        "Auditors": {p.stem for p in agents.glob("*.md")},
        "Pipeline layers": set(pipeline_state.LAYERS),
    }


def test_every_item_has_exactly_one_row(capsys):
    sections = _sections()
    for name, items in _inventory(capsys).items():
        rows = [r[0].strip("`") for r in sections[name]]
        missing = items - set(rows)
        extra = set(rows) - items
        assert not missing, f"{name}: no row for {sorted(missing)}"
        assert not extra, f"{name}: rows for items the code does not have: {sorted(extra)}"
        assert len(rows) == len(set(rows)), f"{name}: an item has two rows"


def test_every_named_file_exists():
    gone = [cell for rows in _sections().values() for row in rows for cell in row[2:]
            if cell != "this page" and not (_ROOT / cell.strip("`")).is_file()]
    assert not gone, f"the feature map names files that do not exist: {gone}"
