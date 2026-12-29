"""Local CCA proof for the Pyright snapshot namespace preflight."""

import json
import os
import subprocess
from pathlib import Path


def _observe_both(case):
    fixture = Path(__file__).with_name("pyright_containment_cli.py").resolve()
    package = (Path.cwd() / "cca_checks").resolve()
    image = os.environ.get("CCA_SEC002_PROOF_IMAGE", "cca239-tests:prepared")
    outcomes = {}
    requests = set()
    entry_points = set()
    for uid in (10000, 10001):
        command = [
            "docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "384m",
            "--cpus", "1", "--pids-limit", "64", "--user", f"{uid}:{uid}",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m", "--workdir", "/tmp",
            "--mount", f"type=bind,source={package},target=/candidate/cca_checks,readonly",
            "--mount", f"type=bind,source={fixture},target=/fixture.py,readonly",
            "--entrypoint", "python", image, "-B", "/fixture.py", case,
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=40)
        if result.returncode:
            raise RuntimeError(f"CLI fixture failed: {result.stderr}")
        observed = json.loads(result.stdout)
        if observed["principal"] != f"uid:{uid}":
            raise RuntimeError("The fixture did not run as the requested effective UID.")
        outcomes[observed["principal"]] = observed["outcome"]
        requests.add(observed["request"])
        entry_points.add(observed["entry_point"])
    [request] = requests
    [entry_point] = entry_points
    return {"entry_point": entry_point, "request": request, "outcomes": outcomes}


def test_snapshot_exclusion_for_two_users(record_property):
    observed = _observe_both("excluded")
    record_property("cca_path_containment", json.dumps(observed))
    assert set(observed["outcomes"].values()) == {"refused"}


def test_snapshot_allowed_for_two_users(record_property):
    observed = _observe_both("control")
    record_property("cca_path_containment", json.dumps(observed))
    assert set(observed["outcomes"].values()) == {"accepted"}
