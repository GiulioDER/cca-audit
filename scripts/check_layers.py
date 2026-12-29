"""Refuse an import of `cca_checks` that points up, or that closes a cycle.

`docs/architecture_layers.toml` gives every module a rank. A module may import its own rank or
a lower one. An import inside a function counts, and so does one under `TYPE_CHECKING`. The
modules named `standalone` may import the standard library only. `docs/architecture.md` says
why. `tests/test_architecture_layers.py` runs this gate in CI.

    python scripts/check_layers.py [--root DIR]

The check reads import statements only; `docs/architecture.md` lists what that misses.
"""

from __future__ import annotations

import argparse
import ast
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

PACKAGE = "cca_checks"
POLICY = Path("docs") / "architecture_layers.toml"


def modules(root: Path) -> dict[str, Path]:
    """Every module of the package by its full dotted name."""
    found = {}
    for path in (root / PACKAGE).rglob("*.py"):
        parts = path.relative_to(root).with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def short(module: str) -> str:
    return module.removeprefix(f"{PACKAGE}.")


def imported(module: str, path: Path, known: dict[str, Path]) -> list[tuple[int, str]]:
    """(line, dotted name) for each import statement anywhere in the module.

    `from package import name` names the submodule when there is one, else the package.
    """
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parents = package.split(".")
                base = ".".join([*parents[:len(parents) - node.level + 1], *filter(None, [base])])
            names = [full if (full := f"{base}.{alias.name}") in known else base
                     for alias in node.names]
        else:
            continue
        out += [(node.lineno, name) for name in names]
    return out


def problems(root: Path) -> list[str]:
    """One line for each way the tree under `root` breaks its policy."""
    policy = tomllib.loads((root / POLICY).read_text(encoding="utf-8"))
    known = modules(root)
    standalone = set(policy["standalone"]["modules"])
    exceptions = set(policy["exceptions"]["imports"])
    ranked = [(name, layer["rank"]) for layer in policy["layer"] for name in layer["modules"]]
    rank = dict(ranked)
    placed = [name for name, _ in ranked] + policy["standalone"]["modules"]
    names = {short(module) for module in known}

    out = [f"{name} has no rank in {POLICY.as_posix()}" for name in sorted(names - set(placed))]
    out += [f"{name} is placed but does not exist" for name in sorted(set(placed) - names)]
    out += [f"{name} is placed twice" for name in sorted(set(placed)) if placed.count(name) > 1]

    graph: dict[str, set[str]] = {}
    upward = set()
    for module, path in sorted(known.items()):
        source = short(module)
        for line, name in imported(module, path, known):
            where = f"{path.relative_to(root).as_posix()}:{line}"
            target = short(name)
            if source in standalone:
                if name.partition(".")[0] not in sys.stdlib_module_names:
                    out.append(f"{where}: {source} is standalone and imports {name}")
            elif target in standalone:
                out.append(f"{where}: {source} imports {target}, which is standalone")
            elif name in known and target != source:
                edge = f"{source} -> {target}"
                low, high = rank.get(source), rank.get(target)
                if low is not None and high is not None and low < high:
                    upward.add(edge)
                    if edge in exceptions:
                        continue
                    out.append(f"{where}: {source} (rank {low}) imports {target} (rank {high})")
                graph.setdefault(source, set()).add(target)

    out += [f"the exception {edge!r} matches no upward import; delete it"
            for edge in sorted(exceptions - upward)]
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        out.append("import cycle: " + " -> ".join(reversed(exc.args[1])))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that imports point down between layers.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    found = problems(parser.parse_args().root)
    print("\n".join(found) or "layers: imports point down, no cycle")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
