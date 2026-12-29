"""`docs/feature-map.md` has one row for every item the code defines, and each row is true.

The inventory comes from the code, never from the map: the subcommands of both command
lines, the claim types the language backends declare, the agent files, the layers
`pipeline_state` records, the hooks the installer prints, the environment knobs the package
names, the gate scripts and the modules. A module's layer comes from
`docs/architecture_layers.toml`. The map states what it means for a test to use a module;
`_uses` is that rule.

Red proof, 2026-12-29. Each was planted in a copy of the tree, alone, and the named test failed
on its assertion with the text quoted:
- a new module `cca_checks/planted.py`: `test_every_module_has_exactly_one_row`, "add to Modules
  in docs/feature-map.md:", then the row to write for `planted`.
- a row for `claim_gone`: the same test, "the module is gone: ['claim_gone']".
- the layer of `claim` changed to Checkers: `test_every_module_row_names_its_layer`, printing the
  row with Foundation.
- `claim`'s test changed to `tests/test_check_docs.py`: `test_every_named_test_uses_its_module`,
  "claim: tests/test_check_docs.py does not use claim". The same test failed for `interpreter`
  via `properties`, and for the `domains` command with the module `claim`.
- the `domains` command's module changed to `domains_gone`: `test_every_named_module_exists`,
  "['domains: domains_gone']".
- `tests/test_repro_gone.py` named by `repro`: `test_every_named_file_exists`, listing it.
- `claim`'s test changed to "none: untested": `test_a_module_without_a_test_has_none`, listing the
  tests that import it; changed to "later": `test_every_row_names_a_test_or_says_why_not`.
- `CCA_TIMEOUT_S` given the module `claim`, and `CCA_CLOCK_STRONG_PARAMS` given the test
  `tests/test_claim.py`: `test_every_knob_row_is_true`, "does not name it". The document of
  `CCA_RUN_REGISTRY` changed to "none": the same test, "the row names no document".
- `"L9"` added to `pipeline_state.LAYERS`, a script `scripts/check_planted.py`, the hook matcher
  `Agent` widened to `Agent|Task`, and the `CCA_TS_TIMEOUT_S` row renamed, one at a time:
  `test_every_item_has_exactly_one_row`, "no row for", naming the section and the item.
"""

import argparse
import ast
import importlib.util
import json
import re
from functools import cache
from pathlib import Path

import pytest

from cca_checks import __main__ as cca_main
from cca_checks import languages, pipeline_state
from cca_checks.plugin import cli as plugin_cli
from cca_checks.plugin import installer

_ROOT = Path(__file__).resolve().parents[1]
_MAP = _ROOT / "docs" / "feature-map.md"
_TOOLS = _ROOT / "cca_checks" / "plugin" / "tools"
_MODULES, _KNOBS = "Modules", "Environment knobs"
_TICKED = re.compile(r"`([^`]+)`")
_TEST = re.compile(r"`([^`]+\.py)`(?: via `([^`]+)`)?")


def _load_check_layers():
    """Import `scripts/check_layers.py` by path; `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location("_map_check_layers",
                                                  _ROOT / "scripts" / "check_layers.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_layers = _load_check_layers()
_KNOWN = check_layers.modules(_ROOT)
_PATHS = {check_layers.short(name): path for name, path in _KNOWN.items()}
_POLICY = check_layers.tomllib.loads((_ROOT / check_layers.POLICY).read_text(encoding="utf-8"))
_LAYER = {m: layer["name"] for layer in _POLICY["layer"] for m in layer["modules"]}
_LAYER.update(dict.fromkeys(_POLICY["standalone"]["modules"], "Standalone"))


def _sections() -> dict[str, list[dict[str, str]]]:
    """Each `## ` heading's table rows, as {column heading: cell}."""
    sections: dict[str, list[dict[str, str]]] = {}
    rows, header = [], []
    for line in _MAP.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            rows, header = sections.setdefault(line[3:].strip(), []), []
        elif line.startswith("|") and not line.startswith("|---"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if header:
                assert len(cells) == len(header), f"wrong number of cells: {line}"
                rows.append(dict(zip(header, cells, strict=True)))
            else:
                header = cells
    return sections


def _key(row: dict[str, str]) -> str:
    return next(iter(row.values())).strip("`")


def _rows() -> list[tuple[str, dict[str, str]]]:
    """(section, row) for every row of the map."""
    return [(name, row) for name, rows in _sections().items() for row in rows]


# The inventory, from the code.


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


def _hooks() -> set[str]:
    """The event and matcher of each hook `install --print-hook` prints."""
    events = json.loads(installer.hook_snippet())["hooks"]
    return {f"{event} {group.get('matcher', '').replace('|', ', ')}".strip()
            for event, groups in events.items() for group in groups}


def _knobs() -> set[str]:
    return {text for name, path in _PATHS.items() if ".test_" not in name
            for text in _strings(path) if re.fullmatch(r"CCA_[A-Z_]+", text)}


def _inventory(capsys) -> dict[str, set[str]]:
    agents = _ROOT / "cca_checks" / "plugin" / "agents"
    return {
        "Commands of `cca-audit`": _installer_commands(),
        "Commands of `python -m cca_checks`": _cca_checks_commands(capsys),
        "Claim types": {ct for b in languages.BACKENDS for ct in b.claim_types},
        "Auditors": {p.stem for p in agents.glob("*.md")},
        "Pipeline layers": set(pipeline_state.LAYERS),
        "Hooks": _hooks(),
        _KNOBS: _knobs(),
        "Repository gates": {f"scripts/{p.name}" for p in (_ROOT / "scripts").glob("check*.py")},
    }


# What a test uses.


@cache
def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"))


@cache
def _strings(path: Path) -> frozenset[str]:
    """Every string in the code, docstrings and other bare strings left out."""
    bare = {id(n.value) for n in ast.walk(_tree(path)) if isinstance(n, ast.Expr)}
    return frozenset(n.value for n in ast.walk(_tree(path))
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and id(n) not in bare)


@cache
def _reached(path: Path) -> frozenset[str]:
    """The modules the file imports, or starts with `-m` in an argument list."""
    module = next((m for m, p in _KNOWN.items() if p == path), "tests")
    names = {name for _, name in check_layers.imported(module, path, _KNOWN)}
    for node in ast.walk(_tree(path)):
        if isinstance(node, (ast.List, ast.Tuple)):
            argv = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
            started = [b for a, b in zip(argv, argv[1:], strict=False) if a == "-m" and b in _KNOWN]
            names.update(f"{m}.__main__" if f"{m}.__main__" in _KNOWN else m for m in started)
    return frozenset(check_layers.short(n) for n in names if n in _KNOWN)


def _run_by_path(module: str) -> bool:
    return _LAYER.get(module) == "Standalone" or module.startswith("plugin.tools.")


def _uses(path: Path, module: str) -> bool:
    """The rule the map states under "When a test uses a module"."""
    if path == _PATHS[module] or module in _reached(path):
        return True
    return _run_by_path(module) and any(
        text.replace("\\", "/").rpartition("/")[2] == _PATHS[module].name
        for text in _strings(path))


def _constants(path: Path, value: str) -> set[str]:
    """The names a module assigns the string `value` to."""
    return {t.id for n in _tree(path).body if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Constant) and n.value.value == value
            for t in n.targets if isinstance(t, ast.Name)}


@cache
def _arguments_and_attributes(path: Path) -> tuple[frozenset[str | None], frozenset[str]]:
    nodes = list(ast.walk(_tree(path)))
    return (frozenset(n.arg for n in nodes if isinstance(n, ast.keyword)),
            frozenset(n.attr for n in nodes if isinstance(n, ast.Attribute)))


def _names_knob(path: Path, knob: str, modules: list[str]) -> bool:
    """The test holds the knob as a string, a keyword argument or its module's constant."""
    if knob in _strings(path):
        return True
    constants = {name for m in modules if m in _reached(path) for name in _constants(_PATHS[m], knob)}
    arguments, attributes = _arguments_and_attributes(path)
    return knob in arguments or bool(constants & attributes)


def _test_files() -> list[Path]:
    return sorted([*(_ROOT / "tests").glob("**/test_*.py"), *_TOOLS.glob("test_*.py")])


def _rel(path: Path) -> str:
    return path.relative_to(_ROOT).as_posix()


def _row_for(module: str, what: str = "<what it does, one short line>", test: str = "") -> str:
    """The module's row, ready to paste, with a test that uses it when there is one."""
    if not test:
        own = f"test_{module.rpartition('.')[2]}.py"
        using = sorted((p for p in _test_files() if _uses(p, module)),
                       key=lambda p: (p.name != own, len(_reached(p)), p.name))
        test = f"`{_rel(using[0])}`" if using else "none: <why no test uses it>"
    layer = _LAYER.get(module, "<its layer in docs/architecture_layers.toml>")
    return f"| `{module}` | {layer} | {what} | {test} |"


# The checks.


def test_every_item_has_exactly_one_row(capsys):
    sections = _sections()
    for name, items in _inventory(capsys).items():
        rows = [_key(r) for r in sections.get(name, [])]
        missing = items - set(rows)
        extra = set(rows) - items
        assert not missing, f"{name}: no row for {sorted(missing)}"
        assert not extra, f"{name}: rows for items the code does not have: {sorted(extra)}"
        assert len(rows) == len(set(rows)), f"{name}: an item has two rows"


def test_every_module_has_exactly_one_row():
    rows = [_key(r) for r in _sections()[_MODULES]]
    missing = [_row_for(m) for m in sorted(_PATHS.keys() - set(rows))]
    gone = sorted(set(rows) - _PATHS.keys())
    assert not missing, "add to Modules in docs/feature-map.md:\n" + "\n".join(missing)
    assert not gone, f"delete from Modules in docs/feature-map.md, the module is gone: {gone}"
    assert len(rows) == len(set(rows)), "a module has two rows"


def test_every_module_row_names_its_layer():
    wrong = [_row_for(_key(r), r["What it does"], r["Test"]) for r in _sections()[_MODULES]
             if _key(r) in _PATHS and r["Layer"] != _LAYER.get(_key(r))]
    assert not wrong, ("the layer differs from docs/architecture_layers.toml; "
                       "the rows should read:\n" + "\n".join(wrong))


def test_every_named_file_exists():
    named = [(_key(row), path) for _, row in _rows()
             for path in _TICKED.findall(row.get("Document", ""))
             + [test for test, _ in _TEST.findall(row["Test"])]]
    gone = [f"{key}: {path}" for key, path in named if not (_ROOT / path).is_file()]
    assert not gone, f"the feature map names files that do not exist: {gone}"


def test_every_row_names_a_test_or_says_why_not():
    wrong = [f"{_key(row)}: {row['Test']!r}" for _, row in _rows()
             if not _TEST.search(row["Test"]) and not re.match(r"none: \w", row["Test"])]
    assert not wrong, f"write a test path in backticks, or `none: ` and the reason: {wrong}"


def test_every_named_module_exists():
    named = [(_key(row), module) for _, row in _rows()
             for module in _TICKED.findall(row.get("Module", ""))
             + [via for _, via in _TEST.findall(row["Test"]) if via]]
    gone = [f"{key}: {module}" for key, module in named if module not in _PATHS]
    assert not gone, f"the feature map names modules that do not exist: {gone}"


def _modules_of(section: str, row: dict[str, str]) -> list[str]:
    cell = next(iter(row.values())) if section == _MODULES else row.get("Module", "")
    return [m for m in _TICKED.findall(cell) if m in _PATHS]


def _reach_problems(section: str, row: dict[str, str]) -> list[str]:
    """Why the row's tests do not show its modules in use; empty when they do."""
    modules, reached, out = _modules_of(section, row), set(), []
    for test, via in _TEST.findall(row["Test"]):
        path = _ROOT / test
        if not path.is_file() or (via and via not in _PATHS):
            continue
        if via:
            hit = {m for m in modules if _uses(path, via) and _uses(_PATHS[via], m)}
        else:
            hit = {m for m in modules if _uses(path, m)}
        if not hit:
            out.append(f"{_key(row)}: {test} does not use {' or '.join(modules)}"
                       + (f" via {via}" if via else ""))
        reached |= hit
    return out or [f"{_key(row)}: no named test uses {m}" for m in modules if m not in reached]


def test_every_named_test_uses_its_module():
    wrong = [problem for section, row in _rows()
             if section != _KNOBS and _modules_of(section, row)
             and not row["Test"].startswith("none: ")
             for problem in _reach_problems(section, row)]
    assert not wrong, ("name a test that uses the module, as the map's section "
                       "'When a test uses a module' says:\n" + "\n".join(wrong))


def test_a_module_without_a_test_has_none():
    wrong = [f"{module}: {_rel(path)}" for row in _sections()[_MODULES]
             if row["Test"].startswith("none: ") for module in _modules_of(_MODULES, row)
             for path in _test_files() if _uses(path, module)]
    assert not wrong, f"the map says no test uses these modules, but one does: {wrong}"


def test_every_knob_row_is_true():
    """The module, the document and the test of a knob's row each name the knob."""
    wrong = []
    for row in _sections()[_KNOBS]:
        knob, modules = _key(row), _modules_of(_KNOBS, row)
        wrong += [f"{knob}: {m} does not name it" for m in modules
                  if knob not in _strings(_PATHS[m])]
        if not _TICKED.search(row["Document"]):
            wrong.append(f"{knob}: the row names no document; describe the knob in "
                         "docs/configuration.md")
        wrong += [f"{knob}: {doc} does not name it" for doc in _TICKED.findall(row["Document"])
                  if knob not in (_ROOT / doc).read_text(encoding="utf-8")]
        named = {_rel(p) for p in _test_files() if _names_knob(p, knob, modules)}
        tests = {test for test, _ in _TEST.findall(row["Test"])}
        wrong += [f"{knob}: {test} does not name it" for test in sorted(tests - named)]
        if not tests and named:
            wrong.append(f"{knob}: the row names no test, but {sorted(named)[0]} names it")
    assert not wrong, "\n".join(wrong)
