"""CI must install what the suite needs, or the suite silently stops testing it.

THE DEFECT CLASS. `tests/test_dev_extra_completeness.py` exists because ~25 substrate
tests `pytest.importorskip`'d a package the `dev` extra did not declare: they skipped
on every CI run, no red, no signal, and the feature's central safety guarantee had
zero coverage. That guard covers PYTHON dependencies declared in pyproject.toml.

The Rust backend reopened the same hole through a different door. `cargo` is not a
pip package, so no extra can declare it; the clippy tests gate on
`shutil.which("cargo")` and skip without it. On a runner that never installs the
toolchain those skips are invisible, and the `--force-warn` guarantee -- the backend's
whole soundness argument -- would go untested forever while CI stayed green.

So this asserts the WORKFLOW installs it. Deliberately a text check on ci.yml and not
a YAML parse: `requires-python = ">=3.10"` and the matrix includes 3.10, where
`tomllib` is not stdlib, and pulling in a YAML parser to guard against a missing
install is a dependency added to protect against missing dependencies.
"""

import pathlib
import re

import pytest

from cca_checks import tsc_check

REPO = pathlib.Path(__file__).resolve().parent.parent
CI = REPO / ".github" / "workflows" / "ci.yml"
TESTS = pathlib.Path(__file__).resolve().parent

# `shutil.which("<tool>")` in a skipif -- the pattern that makes a test conditional
# on an external binary rather than on a Python package.
_WHICH_SKIP = re.compile(r"""shutil\.which\(\s*["']([A-Za-z0-9_.\-]+)["']""")

#: How each external binary is installed by ci.yml. A tool a test gates on, but which
#: nothing here knows how to install, is a hole rather than a passing test -- so an
#: unmapped tool fails this file rather than being skipped over.
_INSTALLED_BY = {
    "cargo": "dtolnay/rust-toolchain",
    "rustc": "dtolnay/rust-toolchain",
    "clippy-driver": "components: clippy",
    "semgrep": "pip install pyright semgrep",
    "pyright": "pip install pyright semgrep",
    "node": "actions/setup-node",
    "npm": "actions/setup-node",
    "tsc": "npm install -g typescript@",
    # Not installed by a step: bash ships with the runner image the jobs run on.
    "bash": "runs-on: ubuntu-latest",
}


def _ci_text() -> str:
    return CI.read_text(encoding="utf-8")


def _gated_tools() -> set[str]:
    """Every external binary some test file makes itself conditional on."""
    found = set()
    for path in TESTS.rglob("test_*.py"):
        found.update(_WHICH_SKIP.findall(path.read_text(encoding="utf-8")))
    return found


def test_ci_workflow_exists():
    assert CI.is_file()


def test_some_test_gates_on_an_external_binary():
    """If this is empty the assertions below are vacuous, and this file would pass
    forever while proving nothing -- the exact failure mode it is written against."""
    assert _gated_tools(), "no test gates on shutil.which(); this guard is inert"


def test_every_externally_gated_tool_is_installed_by_ci():
    """The invariant, not today's list.

    Asserting `"cargo" in ci` would pin the current answer and catch nothing new. This
    asserts the property: every external binary any test makes itself conditional on
    must be installed by the workflow, so the NEXT tool someone gates on is caught too.
    """
    ci = _ci_text()
    for tool in sorted(_gated_tools()):
        marker = _INSTALLED_BY.get(tool)
        assert marker is not None, (
            f"tests gate on `{tool}` but this guard does not know how CI installs "
            f"it; add it to _INSTALLED_BY (and to ci.yml) rather than leaving the "
            f"skip invisible")
        assert marker in ci, (
            f"tests skip themselves when `{tool}` is missing, and ci.yml does not "
            f"install it ({marker!r} not found) -- those tests are skipping on every "
            f"CI run with no red and no signal")


def test_ci_installs_the_rust_toolchain_with_clippy():
    """Named explicitly as well, because clippy is a COMPONENT: a runner can have
    cargo and still not have clippy, and `cargo clippy` then fails as a missing
    subcommand -- which run_clippy maps to None, i.e. every Rust claim escalates and
    the end-to-end verdict tests never actually settle anything."""
    ci = _ci_text()
    assert "dtolnay/rust-toolchain" in ci
    assert "components: clippy" in ci


def test_ci_pins_typescript_to_a_supported_major():
    m = re.search(r"npm install -g typescript@(\d+)\.\d+\.\d+", _ci_text())
    assert m and int(m.group(1)) in tsc_check.SUPPORTED_TS_MAJORS


def test_the_packaging_job_checks_the_probe_ships():
    assert "ts_probe.js" in _ci_text()


def test_ci_installs_the_dev_extra():
    """The tree-sitter grammar rides `[dev]`; test_dev_extra_completeness.py asserts
    it is declared there, and this asserts the workflow actually installs it."""
    assert 'pip install -e ".[dev]"' in _ci_text()


def test_ci_runs_the_configured_type_checker():
    """Installing pyright is not evidence that the project passes pyright."""
    assert "run: python -m pyright" in _ci_text()


def test_ci_runs_the_command_contributors_run():
    """The `checks` job is the only place CI looks for dead code, unused dependencies and
    workflow faults.

    Red proof, 2026-12-29: that step changed to `ruff check cca_checks`; the assertion failed."""
    assert "run: python scripts/check.py" in _ci_text()


def test_the_windows_jobs_cover_every_shard():
    """A shard count that differs from the matrix would leave tests no job runs.

    Red proof, 2026-12-29: the matrix cut to `[1, 2]`; the last assertion failed."""
    ci = _ci_text()
    matrix = re.search(r"shard: \[([\d, ]+)\]", ci)
    count = re.search(r"--shard=\$\{\{ matrix\.shard \}\}/(\d+)", ci)
    assert matrix and count
    assert [int(n) for n in matrix[1].split(",")] == list(range(1, int(count[1]) + 1))


def test_the_windows_jobs_keep_pytest_out_of_the_shared_temp_folder():
    """The checkout is on D: and %TEMP% on C:, so a pytest that a test starts on a file in
    %TEMP% walks down from C: and stats each sibling (samefile_nofollow in _pytest/main.py,
    Windows only). A folder of another worker that vanished in that moment failed a run on
    master on 2026-12-29.

    Red proof, 2026-12-29: against ci.yml at 777261c the assertion failed."""
    assert re.search(r"run: pytest .*--shard=.*--basetemp=\$\{\{ runner\.temp \}\}/pytest", _ci_text())


def test_every_broad_except_marker_gives_its_reason():
    """ruff accepts a bare BLE001 marker; the project does not.

    Red proof, 2026-12-29: the reason removed from the first marker in `_judge`
    (cca_pipeline_guard.py); the assertion failed and named the line."""
    bare = [
        f"{path.relative_to(REPO).as_posix()}:{number}"
        for path in sorted((REPO / "cca_checks").rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1)
        if re.search(r"# noqa: BLE001\s*$", line)
    ]
    assert not bare, f"a BLE001 marker without a reason: {bare}"


WORKFLOWS = REPO / ".github" / "workflows"

# `uses: owner/repo[/path]@<ref>` with whatever follows on the line. Local actions
# (`./...`) and `docker://` images are not fetched from a git ref, so they are left
# to their own rules rather than matched here.
_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*([^\s#]+)(.*)$", re.MULTILINE)
_SHA_PIN = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-/]+@[0-9a-f]{40}$")
_VERSION_COMMENT = re.compile(r"^\s*#\s*v\d")


def _remote_uses() -> list[tuple[str, str, str]]:
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml")):
        for ref, rest in _USES.findall(path.read_text(encoding="utf-8")):
            if ref.startswith(("./", "docker://")):
                continue
            found.append((path.name, ref, rest))
    return found


def test_some_workflow_uses_a_remote_action():
    """Otherwise the pin check below passes over nothing."""
    assert _remote_uses(), "no `uses:` found in .github/workflows; this guard is inert"


def test_every_remote_action_is_pinned_to_a_commit_sha():
    """A tag or branch is a pointer its owner can move, and the publish job hands
    PYPI_API_TOKEN to whatever `pypa/gh-action-pypi-publish@release/v1` resolves to
    at run time. A 40-character SHA is the only ref that names fixed content.

    The trailing `# vX.Y.Z` comment is required too: it is what Dependabot reads to
    propose the next pin, and what a reviewer reads to know which release a SHA is.

    Red proof: against origin/master at d2317de (every action on a tag or branch
    ref) the first assertion fails on `actions/checkout@v7` in ci.yml. Deleting the
    `# v4.3.0` comment from download-artifact in release.yml fails the second.
    """
    for workflow, ref, rest in _remote_uses():
        assert _SHA_PIN.match(ref), (
            f"{workflow}: `{ref}` is not pinned to a full commit SHA; a tag or "
            f"branch can be moved to different code after review")
        assert _VERSION_COMMENT.match(rest), (
            f"{workflow}: `{ref}` has no trailing `# vX.Y.Z` comment naming the "
            f"release the SHA was taken from")


@pytest.mark.parametrize("language", ["python", "rust"])
def test_the_packaging_job_checks_every_backends_catalog(language):
    """A rule file missing from the wheel is invisible to the test job, which runs
    against the source tree. The packaging job is the only place that catches it, and
    it must cover every backend's catalog rather than the one it was written for."""
    assert "semgrep_catalog" in _ci_text(), (
        "the packaging job hardcodes one language's rule files; it must enumerate "
        "them from the backends so a new catalog cannot ship untested")
