"""Run one inert Pyright discovery case as the container's effective user."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ENTRY_POINT = "python -m cca_checks pipeline start"
FILES = {"excluded": "excluded_fixture.py", "control": "ordinary_fixture.py"}
SITE_FIXTURE = """
import ntpath
from types import SimpleNamespace
import sys

from cca_checks import pyright_pilot

assert pyright_pilot.__file__.startswith("/candidate/cca_checks/")
pyright_pilot.sys = SimpleNamespace(platform="win32", version=sys.version)
ntpath.isreserved = lambda component: component == "excluded_fixture.py"
pyright_pilot.resolve_tool = lambda *_: "fixture-pyright"


def scan_fixture(exe, snapshot, paths, skipped):
    expected = "answer = 1\\n" if snapshot.name == "before" else "answer = 2\\n"
    assert len(paths) == 1
    assert (snapshot / paths[0]).read_text(encoding="utf-8") == expected
    return {"files": paths, "version": "fixture", "diagnostics": [], "gaps": {}}


pyright_pilot._scan = scan_fixture
"""


def observe(root, case):
    geteuid = getattr(os, "geteuid", None)
    if not callable(geteuid):
        raise RuntimeError("The containment fixture requires an effective POSIX user ID.")
    name = FILES[case]
    repo = root / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "--quiet")
    (repo / name).write_text("answer = 1\n", encoding="utf-8")
    git("add", name)
    git("-c", "user.name=CLI Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--quiet", "-m", "fixture")
    (repo / name).write_text("answer = 2\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": f"{root}{os.pathsep}/candidate"}

    result = subprocess.run(
        [sys.executable, "-B", "-m", "cca_checks", "pipeline", "start", "--tier",
         "STANDARD", "--no-fix", "--base", "HEAD", "--root", str(repo),
         "--pyright-file", name],
        cwd=repo, env=env, check=True, capture_output=True, text=True, timeout=60,
    )
    advisory = json.loads(result.stdout)["pyright_discovery"]
    record = json.loads((repo / advisory["receipt"]).read_text(encoding="utf-8"))
    if advisory["status"] == "complete" and record["files"] == [name]:
        outcome = "accepted"
    elif (advisory["status"] == "unavailable"
          and record.get("reason") == "a Python path contains a reserved Windows component"):
        outcome = "refused"
    else:
        raise RuntimeError(f"Unexpected advisory state: {advisory['status']}")
    return {"entry_point": ENTRY_POINT, "request": f"--pyright-file {name}",
            "principal": f"uid:{geteuid()}", "outcome": outcome}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="sec002-containment-") as directory:
        root = Path(directory)
        (root / "sitecustomize.py").write_text(SITE_FIXTURE, encoding="utf-8")
        print(json.dumps(observe(root, sys.argv[1])))
