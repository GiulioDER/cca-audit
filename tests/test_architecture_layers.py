"""`scripts/check_layers.py` refuses an import that points up, a cycle, and an unplaced module.

Red proof, 2026-12-29. Each was planted in this tree and removed after;
`test_this_tree_follows_the_layers` failed on its assertion, the list holding one line:
- an upward import inside a function (`claim.py` importing `pipeline_state`):
  "claim (rank 0) imports pipeline_state (rank 4)".
- a cycle through a function (`bugs/records.py` importing `store`):
  "import cycle: bugs.anchor_log -> bugs.records -> bugs.store -> bugs.anchor_log".
- a module without a rank (`cca_checks/planted.py`): "planted has no rank in
  docs/architecture_layers.toml".
- a hook importing `cca_checks` (`cca_stop_guard.py` importing `config`):
  "plugin.hooks.cca_stop_guard is standalone and imports cca_checks.config".
- a stale exception ("claim -> pipeline_state" added to the TOML): "the exception
  'claim -> pipeline_state' matches no upward import; delete it".
  `test_the_exceptions_may_only_shrink` failed too, naming the extra entry.

Red proof of the tests on a small tree, same day, each a mutation of `scripts/check_layers.py`
restored after; the named test failed on its comparison of the returned list:
- `low < high` to `False`: `test_an_upward_import_is_refused_however_it_is_written`, every case.
- `low < high` to `low <= high`: `test_imports_that_point_down_or_sideways_pass`.
- `ast.walk(tree)` to `tree.body`: the function and `TYPE_CHECKING` cases of
  `test_an_upward_import_is_refused_however_it_is_written`, and
  `test_a_cycle_inside_one_rank_is_refused_through_a_function`.
- `prepare()` run on an empty graph: `test_a_cycle_inside_one_rank_is_refused_through_a_function`.
- the package of an `__init__.py` taken as its parent:
  `test_a_relative_import_from_a_subpackage_is_resolved`.
- the unranked, the missing or the duplicate list emptied, one at a time:
  `test_every_module_is_placed_exactly_once`.
- the standard library test or the `target in standalone` branch disabled, one at a time:
  `test_a_standalone_module_imports_the_standard_library_only`.
- the stale list emptied: `test_an_exception_covers_one_import_and_fails_when_that_import_is_gone`.
"""

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]

#: The upward imports that existed when the rule was written. The list may only shrink.
_FIRST_EXCEPTIONS = {
    "pipeline_state -> __main__",
    "pipeline_state -> bugs.holdout",
    "pipeline_state -> dispatch_receipts",
    "pipeline_state -> fix_runs",
    "pipeline_state -> pyright_pilot",
}


def _load():
    """Import `scripts/check_layers.py` by path; `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location("_check_layers",
                                                  _ROOT / "scripts" / "check_layers.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_layers = _load()

_POLICY = """
[[layer]]
rank = 0
modules = ["cca_checks", "low", "low2", "sub"]
[[layer]]
rank = 1
modules = ["high", "sub.inner"]
[standalone]
modules = ["hook"]
[exceptions]
imports = [{exceptions}]
"""


def _problems(tmp_path: Path, files: dict[str, str], exceptions: str = "") -> list[str]:
    """What the check says about a small tree: two layers, one hook, and `files` on top."""
    package = tmp_path / "cca_checks"
    tree = {"__init__": "", "low": "", "low2": "", "high": "", "hook": "", "sub/__init__": "",
            "sub/inner": "", **files}
    for name, text in tree.items():
        path = package / f"{name}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "architecture_layers.toml").write_text(
        _POLICY.format(exceptions=exceptions), encoding="utf-8")
    return check_layers.problems(tmp_path)


def test_this_tree_follows_the_layers():
    assert check_layers.problems(_ROOT) == []


def test_the_exceptions_may_only_shrink():
    policy = check_layers.tomllib.loads(
        (_ROOT / check_layers.POLICY).read_text(encoding="utf-8"))
    assert set(policy["exceptions"]["imports"]) <= _FIRST_EXCEPTIONS


def test_imports_that_point_down_or_sideways_pass(tmp_path):
    assert _problems(tmp_path, {
        "high": "import json\nfrom . import low\nfrom .sub.inner import x\n",
        "low": "from cca_checks import low2\n",
        "sub/inner": "from .. import low\nfrom . import y\n",
        "hook": "import json\nfrom pathlib import Path\n",
    }) == []


@pytest.mark.parametrize("line", [
    "from . import high",
    "from .high import x",
    "import cca_checks.high",
    "from cca_checks import high",
    "from cca_checks.high import x",
    "def f():\n    from . import high",
    "if TYPE_CHECKING:\n    from .high import x",
])
def test_an_upward_import_is_refused_however_it_is_written(tmp_path, line):
    number = line.count("\n") + 1
    assert _problems(tmp_path, {"low": line}) == [
        f"cca_checks/low.py:{number}: low (rank 0) imports high (rank 1)"]


def test_a_relative_import_from_a_subpackage_is_resolved(tmp_path):
    assert _problems(tmp_path, {"sub/__init__": "from .inner import x\n"}) == [
        "cca_checks/sub/__init__.py:1: sub (rank 0) imports sub.inner (rank 1)"]


def test_a_cycle_inside_one_rank_is_refused_through_a_function(tmp_path):
    assert _problems(tmp_path, {
        "low": "from . import low2\n",
        "low2": "def f():\n    from . import low\n",
    }) in (["import cycle: low -> low2 -> low"], ["import cycle: low2 -> low -> low2"])


def test_every_module_is_placed_exactly_once(tmp_path):
    assert _problems(tmp_path, {"new": ""}) == [
        "new has no rank in docs/architecture_layers.toml"]
    (tmp_path / "cca_checks" / "new.py").unlink()
    (tmp_path / "cca_checks" / "low2.py").unlink()
    policy = tmp_path / "docs" / "architecture_layers.toml"
    policy.write_text(policy.read_text(encoding="utf-8").replace('["high"', '["high", "low"'),
                      encoding="utf-8")
    assert check_layers.problems(tmp_path) == ["low2 is placed but does not exist",
                                               "low is placed twice"]


def test_a_standalone_module_imports_the_standard_library_only(tmp_path):
    assert _problems(tmp_path, {
        "hook": "import json\ndef f():\n    from cca_checks import low\nimport pytest\n",
        "high": "from . import hook\n",
    }) == ["cca_checks/high.py:1: high imports hook, which is standalone",
           "cca_checks/hook.py:4: hook is standalone and imports pytest",
           "cca_checks/hook.py:3: hook is standalone and imports cca_checks.low"]


def test_an_exception_covers_one_import_and_fails_when_that_import_is_gone(tmp_path):
    named = '"low -> high"'
    assert _problems(tmp_path / "used", {"low": "from . import high\n",
                                         "high": "from . import low\n"}, named) == []
    assert _problems(tmp_path / "stale", {}, named) == [
        "the exception 'low -> high' matches no upward import; delete it"]
