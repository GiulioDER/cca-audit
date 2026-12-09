"""The repro and property checkers run the target's tests under the target's interpreter.

Each test builds a real project with a real `.venv` holding `venv_only_dep`, a module the
interpreter running CCA does not have, as a project's own package is installed only in
its own venv (mutmut deferred run 20261209T003907Z). The venv reaches pytest and
Hypothesis through a .pth file naming the directories they are installed in, and nothing
else of CCA's environment.
"""
import subprocess
import sys
from pathlib import Path

import hypothesis
import pytest

from cca_checks.property_check import run_properties
from cca_checks.repro_runner import run_repro

VENV_ONLY_DEP = '''\
def boom():
    return 1 / 0


def shrinks(x):
    return -x
'''

REPRO_TEST = '''\
import venv_only_dep


def test_repro():
    venv_only_dep.boom()
'''

PROPERTY_TEST = '''\
from hypothesis import given, strategies as st

import venv_only_dep
from cca_checks.hypo import cca_settings
from cca_checks.properties import assert_monotonic_in


@cca_settings
@given(x=st.floats(0.0, 10.0))
def test_grows(x):
    assert_monotonic_in(venv_only_dep.shrinks, (x,), index=0, direction="increasing",
                        delta=1.0)
'''


@pytest.fixture(scope="module")
def venv_project(tmp_path_factory):
    root = tmp_path_factory.mktemp("proj")
    where = root / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(where)], check=True)
    exe = where / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    purelib = Path(subprocess.run(
        [str(exe), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        capture_output=True, text=True, check=True).stdout.strip())
    (purelib / "venv_only_dep.py").write_text(VENV_ONLY_DEP, encoding="utf-8")
    dirs = {str(Path(m.__file__).resolve().parents[1]) for m in (pytest, hypothesis)}
    (purelib / "outer_site.pth").write_text("\n".join(sorted(dirs)) + "\n", encoding="utf-8")
    (root / "test_repro_dep.py").write_text(REPRO_TEST, encoding="utf-8")
    (root / "t_NUM-1_props.py").write_text(PROPERTY_TEST, encoding="utf-8")
    return root


@pytest.fixture
def in_project(venv_project, monkeypatch):
    monkeypatch.delenv("CCA_TARGET_PYTHON", raising=False)
    monkeypatch.chdir(venv_project)
    return venv_project


def test_venv_only_dep_is_out_of_reach_of_ccas_interpreter(in_project):
    """Control: the scenario holds only while CCA's own interpreter cannot import the dep."""
    probe = subprocess.run([sys.executable, "-c", "import venv_only_dep"],
                           capture_output=True, text=True)
    assert probe.returncode != 0


def test_a_repro_runs_under_the_projects_own_venv(in_project):
    """Invariant: run_repro runs pytest with the project's `.venv` interpreter, so a repro
    importing what only that venv installs is judged on the error it raises.

    Failure mode: run_repro launched `sys.executable`, so the import failed at collection
    (rc 2) and a repro that reproduces its ZeroDivisionError came back UNCERTAIN.
    Red 2026-12-09 on VPS2: `cca_checks/repro_runner.py` as on origin/master 7bab30d;
    failed at `assert v.verdict == "CONFIRMED"` with UNCERTAIN ("pytest rc=2",
    "No module named 'venv_only_dep'").
    """
    v = run_repro("BUG-1", "test_repro_dep.py", "ZeroDivisionError")
    assert v.verdict == "CONFIRMED", v.evidence


def test_a_property_runs_under_the_projects_own_venv(in_project):
    """Invariant: run_properties runs the property test with the project's `.venv`
    interpreter and still finds `cca_checks.properties`, which that venv lacks.

    Failure mode: run_properties launched `sys.executable`, so `import venv_only_dep`
    failed at collection and a violated property came back UNCERTAIN.
    Red 2026-12-09 on VPS2, twice: `cca_checks/property_check.py` as on origin/master
    7bab30d failed at `assert v.verdict == "CONFIRMED"` with UNCERTAIN ("No module named
    'venv_only_dep'"); the fix with `with_cca=False` in `run_properties` failed at the same
    assertion with "No module named 'cca_checks'".
    """
    v = run_properties("NUM-1", "t_NUM-1_props.py")
    assert v.verdict == "CONFIRMED", v.evidence


def test_the_checkers_use_the_configured_interpreter(in_project, tmp_path, monkeypatch):
    """CCA_TARGET_PYTHON names the interpreter for a project whose venv is elsewhere.

    Red 2026-12-09 on VPS2: both checkers as on origin/master 7bab30d; failed at the
    run_repro assertion with UNCERTAIN.
    """
    for name in ("test_repro_dep.py", "t_NUM-1_props.py"):
        (tmp_path / name).write_text((in_project / name).read_text(encoding="utf-8"),
                                     encoding="utf-8")
    exe = str(in_project / ".venv" / ("Scripts/python.exe" if sys.platform == "win32"
                                      else "bin/python"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CCA_TARGET_PYTHON", exe)
    assert run_repro("BUG-1", "test_repro_dep.py", "ZeroDivisionError").verdict == "CONFIRMED"
    assert run_properties("NUM-1", "t_NUM-1_props.py").verdict == "CONFIRMED"


def test_a_configured_interpreter_that_is_missing_escalates(tmp_path, monkeypatch):
    """A CCA_TARGET_PYTHON naming no file is reported, never replaced by CCA's interpreter.

    Red 2026-12-09 on VPS2: both checkers as on origin/master 7bab30d; failed at
    `assert "CCA_TARGET_PYTHON" in v.evidence`, the evidence being pytest rc=4 on t.py.
    """
    monkeypatch.setenv("CCA_TARGET_PYTHON", str(tmp_path / "no" / "python"))
    for v in (run_repro("BUG-1", "t.py", "ZeroDivisionError"),
              run_properties("NUM-1", "t.py")):
        assert v.verdict == "UNCERTAIN"
        assert "CCA_TARGET_PYTHON" in v.evidence
