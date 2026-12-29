"""What the evidence of a red-state proof holds: the test a node id names, and what a
`path-containment` proof observed.

Each test of a path-containment proof reports one observation, as the JUnit property
`cca_path_containment`: the entry point, the request, and its outcome for two OS principals. This
module reads an observation out of a pytest report, judges the four a proof collects, and compares
the receipt with the tree and the saved file. `plugin/tools/cca_tautology_check.py` runs the tests
and builds the receipt; nothing here runs project code.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from xml.etree import ElementTree

from . import deferred, layer_outputs, pipeline_state

FAILURE_CHARS = 512
_CONTAINMENT_PROPERTY = "cca_path_containment"
_CONTAINMENT_PHASES = {
    "before_exclusion": "accepted",
    "after_exclusion": "refused",
    "before_control": "accepted",
    "after_control": "accepted",
}
_UID = re.compile(r"uid:(?:0|[1-9][0-9]{0,9})")
_SID = re.compile(r"S-1-(?:0|[1-9][0-9]{0,14})(?:-(?:0|[1-9][0-9]{0,9})){1,15}")


def source_of(nodeid: str, *, function_only: bool = False) -> str | None:
    """The source of the test function `nodeid` names, signature and fixtures included;
    None when it is not a Python test this can find."""
    path, *names = nodeid.split("::")
    if not names or not path.endswith(".py"):
        return None
    names[-1] = names[-1].split("[", 1)[0]          # a parametrize id is not part of the name
    try:
        text = Path(path).read_text(encoding="utf-8")
        tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError):
        return None
    scope: list[ast.stmt] = tree.body
    found: ast.AST | None = None
    for name in names:
        found = next((n for n in scope if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name), None)
        if found is None:
            return None
        scope = found.body
    if function_only and not isinstance(found, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    return ast.get_source_segment(text, found) if found is not None else None


def split_node(nodeid: str) -> tuple[Path, str]:
    path, sep, selector = nodeid.partition("::")
    function = selector.partition("[")[0]
    if not sep or not path or not all(part.isidentifier() for part in function.split("::")):
        raise ValueError("path-containment requires a specific pytest test node")
    return Path(path).resolve(), selector


def reported_name(nodeid: str) -> str:
    function, bracket, parameter = nodeid.partition("::")[2].partition("[")
    return function.rsplit("::", 1)[-1] + bracket + parameter


def bound_node(node: tuple[Path, str]) -> str:
    path, selector = node
    root = Path.cwd().resolve()
    if not path.is_relative_to(root):
        raise ValueError("path-containment test files must be inside the audited tree")
    relative = path.relative_to(root)
    if relative.is_relative_to(pipeline_state.core.EXCLUDED):
        raise ValueError("path-containment test files must be visible to the tree fingerprint")
    filename = relative.as_posix()
    tracked = pipeline_state._git(root, "ls-files", "-z", "--cached", "--others",
                                  "--exclude-standard", "--", f":(literal){filename}")
    if tracked is None or tracked.returncode or not tracked.stdout:
        raise ValueError("path-containment test files must be visible to the tree fingerprint")
    definition = f"{filename}::{selector.partition('[')[0]}"
    if source_of(definition, function_only=True) is None:
        raise ValueError("path-containment requires a named Python test function")
    return f"{filename}::{selector}"


def _principal_kind(name: str) -> str:
    if _UID.fullmatch(name) and int(name[4:]) < 2**32 - 1:
        return "uid"
    if _SID.fullmatch(name):
        authority, *parts = (int(value) for value in name[4:].split("-"))
        if authority < 2**48 and all(part < 2**32 for part in parts):
            return "sid"
    return ""


def _valid_observation(data: object) -> bool:
    if not isinstance(data, dict) or set(data) != {"entry_point", "request", "outcomes"}:
        return False
    if not all(isinstance(data[key], str) and data[key].strip()
               for key in ("entry_point", "request")):
        return False
    outcomes = data["outcomes"]
    if not isinstance(outcomes, dict) or len(outcomes) != 2:
        return False
    if not all(isinstance(key, str) and value in ("accepted", "refused")
               for key, value in outcomes.items()):
        return False
    first, second = (_principal_kind(key) for key in outcomes)
    return bool(first) and first == second


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate containment observation key")
    return result


def observation(cases: list[ElementTree.Element], returncode: int,
                test_name: str | None = None) -> dict | None:
    if len(cases) != 1 or returncode not in (0, 1):
        return None
    case = cases[0]
    if test_name is not None and case.get("name") != test_name:
        return None
    if case.find("skipped") is not None or case.find("error") is not None:
        return None
    if len(case.findall("failure")) != returncode:
        return None
    props = [prop for prop in case.findall("./properties/property")
             if prop.get("name") == _CONTAINMENT_PROPERTY]
    if len(props) != 1:
        return None
    try:
        data = json.loads(props[0].get("value", ""), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        return None
    return data if _valid_observation(data) else None


def containment_problem(data: dict) -> str | None:
    for phase, outcome in _CONTAINMENT_PHASES.items():
        observation = data.get(phase)
        label = phase.replace("_", " ")
        if not isinstance(observation, dict) or not _valid_observation(observation):
            return f"path-containment proof is missing a valid {label} observation"
        if set(observation["outcomes"].values()) != {outcome}:
            return f"both principals must be {outcome} in the {label} observation"
    before = data["before_exclusion"]
    if any(entry["entry_point"] != before["entry_point"]
           or set(entry["outcomes"]) != set(before["outcomes"])
           for entry in (data[phase] for phase in _CONTAINMENT_PHASES)):
        return "path-containment observations must share the same entry point and principals"
    if (before["request"] != data["after_exclusion"]["request"]
            or data["before_control"]["request"] != data["after_control"]["request"]):
        return "each path-containment request must match across both trees"
    if before["request"] == data["before_control"]["request"]:
        return "path-containment exclusion and control need distinct requests"
    failure = data.get("before_failure")
    if not isinstance(failure, str) or not 0 < len(failure) <= FAILURE_CHARS:
        return "path-containment proof needs the exclusion test failure message"
    return None


def proof_tree() -> str:
    state = pipeline_state.load(".")
    if state is None or state.tier not in layer_outputs.PATH_CONTAINMENT_TIERS:
        raise ValueError("path-containment proofs need an open STANDARD or DEEP run")
    tree = pipeline_state.current_tree(state, ".")
    if tree is None:
        raise ValueError("cannot fingerprint the current path-containment proof tree")
    return tree


def require_saved(rows: list[dict]) -> None:
    state = pipeline_state.load(".")
    if state is None:
        raise ValueError("cannot bind the saved path-containment proof to an open run")
    path = deferred.runs_dir(".") / state.run_id / "L5.6.json"
    try:
        saved = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read the saved path-containment proof") from exc
    if not isinstance(saved, list) or any(row not in saved for row in rows):
        raise ValueError("saved path-containment proof does not match the verified evidence")
