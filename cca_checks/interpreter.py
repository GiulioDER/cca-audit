"""The interpreter a checker runs the target project's tests with.

Every checker that launches pytest on the project under audit takes its interpreter from
`target_python`, so none of them chooses one separately. The interpreter running CCA is
the wrong one whenever the project keeps its dependencies in its own environment: a test
importing the project's package fails there on ImportError, which each checker reads as
"could not run" (INCONCLUSIVE, UNCERTAIN) although the test would have settled the claim.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

#: Where a project keeps its own virtual environment, relative to the project root.
VENV_DIRS = (".venv", "venv")

#: Runs pytest after appending one directory to `sys.path`: the target's own packages
#: keep precedence, and what only CCA's environment has (cca_checks for a property
#: test) is still found. runpy reports a missing pytest as "No module named pytest",
#: as `python -m pytest` does, which the checkers test for.
_PYTEST_WITH_EXTRA_PATH = (
    "import runpy, sys; sys.path.append(sys.argv.pop(1)); "
    "runpy.run_module('pytest', run_name='__main__', alter_sys=True)"
)


def target_python(root: Path = Path(".")) -> str:
    """CCA_TARGET_PYTHON when set, else the project's venv at `.venv` or `venv`, else
    the interpreter running CCA.

    ValueError when CCA_TARGET_PYTHON names no file: running the tests under another
    interpreter instead is the defect this exists to prevent.
    """
    configured = os.environ.get("CCA_TARGET_PYTHON", "").strip()
    if configured:
        if not Path(configured).is_file():
            raise ValueError(f"CCA_TARGET_PYTHON={configured} is not a file; point it at "
                             f"the interpreter that runs the project's tests")
        return configured
    for venv in VENV_DIRS:
        for exe in (root / venv / "Scripts" / "python.exe", root / venv / "bin" / "python"):
            if exe.is_file():
                # absolute(), not resolve(): a POSIX venv python is a symlink to the base one.
                return str(exe.absolute())
    return sys.executable


def pytest_argv(python: str, args: list[str], *, with_cca: bool = False) -> list[str]:
    """The argv that runs pytest with `args` under `python`.

    `with_cca` makes this package importable to the tests as a last resort, for test
    files that call its helpers (`cca_checks.properties`) under the project's interpreter.
    """
    if not with_cca:
        return [python, "-m", "pytest", *args]
    cca_root = str(Path(__file__).resolve().parent.parent)
    return [python, "-c", _PYTEST_WITH_EXTRA_PATH, cca_root, *args]


def pytest_env() -> dict[str, str]:
    """The environment the project's tests run in: no bytecode, also from a process a test starts.

    A `.pyc` left in a project that does not ignore it reads as an edit made during the run.
    """
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
