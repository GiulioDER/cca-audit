"""The gate scripts fail for the defect each one is there to catch.

Red proof, 2026-12-29, each a mutation of the script restored after:
- `check.run` reported a gate that did not run as "pass":
  `test_check_fails_when_a_tool_is_missing` failed, `assert 0 == 1`.
- `check.run` returned 0 always: `test_check_fails_when_one_gate_fails_and_shows_its_output`
  failed, `assert 0 == 1`.
- `check.gates` looked for "layers" only:
  `test_check_runs_the_layer_and_size_gates_once_they_exist` failed on its set comparison.
- `check_skips.problems` without its first list, then without its second:
  `test_only_the_listed_tests_may_skip` failed, `assert 0 == 1`, for the unlisted skip and
  for the listed test that ran. With xfails counted as skips it failed, `assert 1 == 0`.
- `check_dead_code.unused` without `tests` in the scan reported `used` too, and with nothing
  in REPORTED reported nothing: `test_dead_code_is_reported_unless_a_test_uses_it` failed on
  its comparison both times.
- `check_skips.main` reading only the first report:
  `test_the_reports_of_one_run_are_read_together` failed, `assert 1 == 0`.
- `conftest.in_shard` comparing with `index` instead of `index - 1`:
  `test_the_shards_run_every_test_exactly_once` failed, some tests ran in no shard.
- `conftest.pytest_collection_modifyitems` copying the shard to an environment variable and
  reading it back: `test_a_shard_does_not_reach_a_pytest_that_a_test_starts` failed, the inner
  run said "1 deselected". Ignoring the option in the xdist workers: it failed, "2 passed".
"""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import in_shard

_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load("check")
check_skips = _load("check_skips")

_PASS = ("good", None, [sys.executable, "-c", "pass"])


def test_check_fails_when_a_tool_is_missing(tmp_path, capsys):
    """A gate that did not run must never read as one that passed, by module or by binary."""
    missing = [("by module", "no_such_module_zz", [sys.executable, "-c", "pass"]),
               ("by binary", None, [None, "--flag"])]
    assert check.run([_PASS, *missing], tmp_path) == 1
    out = capsys.readouterr().out
    assert out.count("NOT RUN") == 2
    assert out.count("pass") == 1


def test_check_fails_when_one_gate_fails_and_shows_its_output(tmp_path, capsys):
    bad = ("bad", None, [sys.executable, "-c", "print('the finding'); raise SystemExit(3)"])
    assert check.run([bad, _PASS], tmp_path) == 1
    out = capsys.readouterr().out
    assert "the finding" in out
    assert [line.split() for line in out.splitlines()[-2:]] == [["bad", "FAIL"], ["good", "pass"]]


def test_check_passes_when_every_gate_passes(tmp_path):
    """The control for the two tests above."""
    assert check.run([_PASS], tmp_path) == 0


def test_check_runs_the_layer_and_size_gates_once_they_exist(tmp_path):
    before = {name for name, _, _ in check.gates(tmp_path)}
    (tmp_path / "scripts").mkdir()
    for name in ("layers", "size"):
        (tmp_path / "scripts" / f"check_{name}.py").write_text("", encoding="utf-8")
    assert {name for name, _, _ in check.gates(tmp_path)} - before == {"layers", "size"}


_REPORT = """<testsuites><testsuite>
<testcase classname="tests.test_a" name="test_ran"/>
<testcase classname="tests.test_a" name="test_xfails"><skipped type="pytest.xfail" message=""/></testcase>
<testcase classname="tests.test_a" name="test_skips"><skipped type="pytest.skip" message="no tool"/></testcase>
<testcase classname="" name="tests.test_b"><skipped type="pytest.skip" message="no module"/></testcase>
</testsuite></testsuites>"""


@pytest.mark.parametrize("listed, code, said", [
    ({"tests.test_a::test_skips": "", "tests.test_b": ""}, 0, "2 skipped, 2 expected"),
    ({"tests.test_a::test_skips": ""}, 1, "skipped but not listed: tests.test_b (no module)"),
    ({"tests.test_a::test_skips": "", "tests.test_b": "", "tests.test_a::test_ran": ""}, 1,
     "listed but not skipped: tests.test_a::test_ran"),
])
def test_only_the_listed_tests_may_skip(tmp_path, monkeypatch, capsys, listed, code, said):
    report = tmp_path / "report.xml"
    report.write_text(_REPORT, encoding="utf-8")
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps({"linux": listed}), encoding="utf-8")
    monkeypatch.setattr(check_skips, "EXPECTED", expected)
    assert check_skips.main([str(report), "--platform", "linux"]) == code
    assert said in capsys.readouterr().out


def test_the_reports_of_one_run_are_read_together(tmp_path, monkeypatch):
    """Each Windows job reports a third of the suite, so no single report has every skip."""
    names = []
    for test in ("test_one", "test_two"):
        names.append(tmp_path / f"{test}.xml")
        names[-1].write_text(
            f'<testsuite><testcase classname="tests.test_a" name="{test}">'
            '<skipped type="pytest.skip" message=""/></testcase></testsuite>', encoding="utf-8")
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps(
        {"win32": {"tests.test_a::test_one": "", "tests.test_a::test_two": ""}}), encoding="utf-8")
    monkeypatch.setattr(check_skips, "EXPECTED", expected)
    assert check_skips.main(["--platform", "win32", *map(str, names)]) == 0
    assert check_skips.main(["--platform", "win32", str(names[0])]) == 1


def test_the_shards_run_every_test_exactly_once():
    nodeids = [f"tests/test_x.py::test_{n}" for n in range(300)]
    runs = [sum(in_shard(nodeid, f"{i}/3") for i in (1, 2, 3)) for nodeid in nodeids]
    assert runs == [1] * len(nodeids)


_OUTER = """import subprocess, sys

def test_outer():
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/{inner}.py"],
                         capture_output=True, text=True)
    assert "1 passed" in run.stdout, run.stdout
"""


def test_a_shard_does_not_reach_a_pytest_that_a_test_starts(tmp_path):
    """`property_check` and `repro_runner` run pytest on files under tests/, which load this
    conftest again. The xdist workers must still get the shard: `test_inner` belongs to
    another one, so the outer run passes one test and not two."""
    tests = tmp_path / "tests"
    tests.mkdir()
    shutil.copy(_ROOT / "tests" / "conftest.py", tests)
    shard = next(s for s in ("1/3", "2/3", "3/3")
                 if in_shard("tests/test_outer.py::test_outer", s))
    inner = next(name for name in (f"test_inner{n}" for n in range(100))
                 if not in_shard(f"tests/{name}.py::test_inner", shard))
    (tests / "test_outer.py").write_text(_OUTER.format(inner=inner), encoding="utf-8")
    (tests / f"{inner}.py").write_text("def test_inner():\n    pass\n", encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n", "2", f"--shard={shard}", "tests"],
        cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "1 passed" in run.stdout, run.stdout


def test_dead_code_is_reported_unless_a_test_uses_it(tmp_path):
    for folder in ("cca_checks", "scripts", "tests"):
        (tmp_path / folder).mkdir()
    (tmp_path / "cca_checks" / "m.py").write_text(
        "def used():\n    pass\n\n\ndef dead():\n    pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_m.py").write_text(
        "from cca_checks.m import used\n\n\ndef test_it():\n    used()\n", encoding="utf-8")
    assert [name for name, _ in _load("check_dead_code").unused(tmp_path)] == ["dead"]
