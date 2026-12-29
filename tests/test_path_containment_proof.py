"""Exercise path-containment proof policy with inert request outcomes."""
import json
from pathlib import Path
from xml.etree import ElementTree

import pytest
from conftest import findings_output, write_output
from test_access_control_proof import _through_l5

from cca_checks import pipeline_state as ps
from cca_checks import proof_evidence, run_record, run_start
from cca_checks.plugin.tools import cca_tautology_check as tc

KEY = "FIX-001"
EXCLUSION = "test_boundary.py::test_exclusion"
CONTROL = "test_boundary.py::test_control"

FIXTURE = '''\
import json

import pytest

from app import MODE


def observe(record_property, request, first, second, *, entry="validate", same=False):
    principals = {"uid:10000": first, "uid:10001" if not same else "uid:10000": second}
    record_property("cca_path_containment", json.dumps({
        "entry_point": entry, "request": request, "outcomes": principals,
    }))


def test_exclusion(record_property):
    if MODE == "skip":
        pytest.skip("fixture")
    outcome = "accepted" if MODE in {"before", "still-accepts"} else "refused"
    if MODE != "missing":
        observe(record_property, "sample-b" if MODE == "changed-request" else "sample-a",
                outcome, outcome, same=MODE == "same-user")
    assert outcome == "refused"


def test_control(record_property):
    outcome = "refused" if MODE == "broken-control" else "accepted"
    observe(record_property, "sample-a" if MODE == "matching-request" else "sample-c",
            outcome, outcome, entry="other" if MODE == "other-entry" else "validate")
    assert outcome == "accepted"
'''


@pytest.fixture
def containment_run(git_repo, monkeypatch):
    _through_l5(git_repo, "logic-error")
    state = ps.load(git_repo)
    # Emulate an existing serialized run independently of current L2 input validation.
    stored_l2 = git_repo / state.layers["L2"]["output"]
    findings = json.loads(stored_l2.read_bytes())
    findings[0]["defect_class"] = "path-containment"
    stored_l2.write_text(json.dumps(findings), encoding="utf-8")
    monkeypatch.chdir(git_repo)
    return git_repo, state


def test_a_bare_red_cannot_record_a_containment_fix(containment_run, monkeypatch):
    """At b6f50a9 the local verifier returned success for a bare RED."""
    repo, _ = containment_run
    monkeypatch.setattr(tc, "verify", lambda proofs, snapdir: [
        tc.ProofResult(KEY, EXCLUSION, tc.RED, "ordinary assertion"),
    ])
    code = tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}", "--record"])
    assert code == 1
    assert ps.load(repo).layers["L5.6"]["status"] == "failed"


def test_the_shared_writer_refuses_a_bare_containment_red(containment_run):
    """At b6f50a9 the shared gate returned success for a bare RED."""
    repo, state = containment_run
    results = [tc.ProofResult(KEY, EXCLUSION, tc.RED, "ordinary assertion")]
    assert tc._record("done", "1 RED", results) == 2
    assert "L5.6" not in ps.load(repo).layers
    with pytest.raises(ValueError, match="path-containment"):
        tc._save_proofs(results)
    assert not (repo / ".claude" / "audits" / "runs" / state.run_id / "L5.6.json").exists()


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_shared_writer_refuses_an_unreadable_recorded_l2(git_repo, monkeypatch, damage):
    """Treating an unreadable L2 as unrecorded failed both refusal assertions."""
    run_start.start("STANDARD", root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    findings = findings_output(git_repo, 1, classes={"F-1": "path-containment"})
    state = run_record.record("L2", counts={"unique": 1}, output=findings, root=git_repo)
    stored = git_repo / state.layers["L2"]["output"]
    if damage == "missing":
        stored.unlink()
    else:
        stored.write_text("{", encoding="utf-8")

    monkeypatch.chdir(git_repo)
    results = [tc.ProofResult(KEY, EXCLUSION, tc.RED, "ordinary assertion")]
    with pytest.raises(ValueError, match="L2's stored file is missing or unreadable"):
        tc._save_proofs(results)
    assert not (git_repo / ".claude" / "audits" / "runs" / state.run_id / "L5.6.json").exists()


def _fixture(repo, before, after):
    app = repo / "app.py"
    app.write_text(f"MODE = {before!r}\n", encoding="utf-8")
    tc.cmd_snapshot([Path("app.py")], tc.DEFAULT_SNAPDIR)
    app.write_text(f"MODE = {after!r}\n", encoding="utf-8")
    (repo / "test_boundary.py").write_text(FIXTURE, encoding="utf-8")


def test_containment_requires_consistent_requests_and_observed_outcomes(containment_run, capsys):
    repo, state = containment_run
    _fixture(repo, "before", "fixed")
    capsys.readouterr()
    code = tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}", "--containment-control",
                    f"{KEY}={CONTROL}", "--record", "--json"])
    [result] = json.loads(capsys.readouterr().out)
    assert result["verdict"] == tc.RED, result
    assert code == 0
    assert (repo / "app.py").read_text(encoding="utf-8") == "MODE = 'fixed'\n"
    receipt = result["containment"]
    assert receipt["control"] == CONTROL
    assert "accepted" in receipt["before_failure"]
    assert len(receipt["before_failure"]) <= 512
    assert set(receipt["before_exclusion"]["outcomes"].values()) == {"accepted"}
    assert set(receipt["after_exclusion"]["outcomes"].values()) == {"refused"}
    assert receipt["after_control"] == receipt["before_control"]
    path = repo / ".claude" / "audits" / "runs" / state.run_id / "L5.6.json"
    [saved] = json.loads(path.read_bytes())
    assert saved["containment"] == receipt


def _observation(request, outcome):
    return {"entry_point": "validate", "request": request,
            "outcomes": {"uid:10000": outcome, "uid:10001": outcome}}


@pytest.mark.parametrize(("changed", "reason"), [
    ("receipt", "saved path-containment proof"),
    ("tree", "proof tree changed"),
    ("snapshot", "snapshot files do not match"),
])
def test_record_checks_persisted_receipt_and_source_bindings(containment_run, capsys, changed, reason):
    """Bypassing the receipt, tree and snapshot guards returned 0 for each invalid proof."""
    repo, state = containment_run
    _fixture(repo, "before", "fixed")
    where = tc.DEFAULT_SNAPDIR
    data = {
        "control": CONTROL,
        "before_failure": "AssertionError: expected refusal",
        "tree": ps.current_tree(state, repo),
        "snapshot_sha256": tc._containment_snapshot(where),
        "before_exclusion": _observation("sample-a", "accepted"),
        "after_exclusion": _observation("sample-a", "refused"),
        "before_control": _observation("sample-b", "accepted"),
        "after_control": _observation("sample-b", "accepted"),
    }
    results = [tc.ProofResult(KEY, EXCLUSION, tc.RED, "", where.as_posix(), containment=data)]
    if changed != "receipt":
        tc._save_proofs(results)
    if changed == "tree":
        (repo / "app.py").write_text("MODE = 'another'\n", encoding="utf-8")
    elif changed == "snapshot":
        (where / "prefix" / "app.py").write_text("MODE = 'another'\n", encoding="utf-8")
    assert tc._record("done", "1 RED", results) == 2
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize(("phase", "change", "reason"), [
    ("before_exclusion", {"outcomes": {"uid:10000": "accepted"}}, "valid before exclusion"),
    ("after_exclusion", None, "valid after exclusion"),
    ("after_exclusion", {"request": "sample-d"}, "match across both trees"),
    ("after_control", {"outcomes": {"uid:10000": "refused", "uid:10001": "refused"}},
     "accepted in the after control"),
    ("after_control", {"entry_point": "other"}, "same entry point and principals"),
    ("after_control", {"outcomes": {"uid:10000": "accepted", "uid:10002": "accepted"}},
     "same entry point and principals"),
])
def test_mismatched_observations_do_not_prove_containment(phase, change, reason):
    """An accept-all observation judge failed every rejection-reason assertion."""
    data = {
        "before_exclusion": _observation("sample-a", "accepted"),
        "after_exclusion": _observation("sample-a", "refused"),
        "before_control": _observation("sample-b", "accepted"),
        "after_control": _observation("sample-b", "accepted"),
    }
    data[phase] = None if change is None else {**data[phase], **change}
    assert reason in (proof_evidence.containment_problem(data) or "")


@pytest.mark.parametrize("mark", ["skipped", "error", "duplicate-property", "multiple", "none"])
def test_observation_requires_one_completed_pytest_case(mark):
    """An unconditional observation failed all evidence rejection assertions."""
    case = ElementTree.Element("testcase")
    props = ElementTree.SubElement(case, "properties")
    payload = json.dumps(_observation("sample-a", "accepted"))
    attributes = {"name": "cca_path_containment", "value": payload}
    if mark != "none":
        ElementTree.SubElement(props, "property", attributes)
    if mark in ("skipped", "error"):
        ElementTree.SubElement(case, mark)
    elif mark == "duplicate-property":
        ElementTree.SubElement(props, "property", attributes)
    cases = [case, case] if mark == "multiple" else [case]
    assert proof_evidence.observation(cases, 0) is None


@pytest.mark.parametrize("defect_class", ["access-control", "logic-error"])
def test_other_classes_cannot_request_containment(git_repo, monkeypatch, defect_class):
    _through_l5(git_repo, defect_class)
    monkeypatch.chdir(git_repo)
    with pytest.raises(SystemExit, match="recorded path-containment"):
        tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}", "--containment-control",
                 f"{KEY}={CONTROL}"])


def test_one_finding_cannot_mix_access_and_containment_flags(containment_run):
    with pytest.raises(SystemExit, match="access-control flags"):
        tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}", "--containment-control",
                 f"{KEY}={CONTROL}", "--route", "F-1=/dummy"])


def test_control_must_name_a_separate_node(containment_run):
    with pytest.raises(SystemExit, match="separate test node"):
        tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}", "--containment-control",
                 f"{KEY}=./{EXCLUSION}"])



@pytest.mark.parametrize("tier", ["FAST", "LITE"])
def test_incomplete_tiers_cannot_record_containment_findings(git_repo, tier):
    """Adding FAST and LITE to the supported tiers made both refusal assertions fail."""
    run_start.start(tier, root=git_repo)
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    output = findings_output(git_repo, 1, classes={"F-1": "path-containment"})
    with pytest.raises(ps.RecordRefused, match="requires STANDARD or DEEP"):
        run_record.record("L2", counts={"unique": 1}, output=output, root=git_repo)



@pytest.mark.parametrize(("defect_class", "expected"), [
    ("logic-error", 0), ("access-control", 1), ("path-containment", 1),
])
def test_valid_finding_id_alias_keeps_its_proof_policy(
    containment_run, monkeypatch, defect_class, expected,
):
    """The direct finding lookup raised KeyError on this valid L4 alias."""
    repo, state = containment_run
    l2 = repo / state.layers["L2"]["output"]
    findings = json.loads(l2.read_bytes())
    findings[0]["defect_class"] = defect_class
    l2.write_text(json.dumps(findings), encoding="utf-8")
    l4 = repo / state.layers["L4"]["output"]
    fixes = json.loads(l4.read_bytes())
    fixes[0]["finding_id"] = fixes[0].pop("finding")
    l4.write_text(json.dumps(fixes), encoding="utf-8")
    monkeypatch.setattr(tc, "verify", lambda proofs, snapdir: [
        tc.ProofResult(KEY, EXCLUSION, tc.RED, "ordinary assertion"),
    ])
    try:
        code = tc.main(["verify", "--proof", f"{KEY}={EXCLUSION}"])
    except KeyError as exc:
        pytest.fail(f"valid L4 finding_id alias raised {exc!r}")
    assert code == expected



@pytest.mark.parametrize(("target", "reason"), [
    ("outside", "inside the audited tree"),
    ("ignored", "visible to the tree fingerprint"),
])
def test_unbound_test_sources_do_not_run(containment_run, monkeypatch, target, reason):
    """Without Git source binding, both nodes reached verify and did not refuse."""
    repo, _ = containment_run
    _fixture(repo, "before", "fixed")
    control, exclusion = CONTROL, EXCLUSION
    if target == "outside":
        (repo.parent / "outside.py").write_text("def test_outside(): pass\n", encoding="utf-8")
        exclusion = "../outside.py::test_outside"
    else:
        (repo / ".claude" / "ignored.py").write_text("def test_ignored(): pass\n", encoding="utf-8")
        control = ".claude/ignored.py::test_ignored"
    invoked = []

    def verify(proofs, snapdir, **kwargs):
        invoked.append(proofs)
        return []

    monkeypatch.setattr(tc, "verify", verify)
    with pytest.raises(SystemExit, match=reason):
        tc.main(["verify", "--proof", f"{KEY}={exclusion}", "--containment-control",
                 f"{KEY}={control}"])
    assert not invoked



def test_a_containment_snapshot_cannot_replace_the_proof_source(tmp_path, monkeypatch):
    """Before checking snapshot membership, this did not refuse the test source."""
    (tmp_path / "test_boundary.py").write_text(FIXTURE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    tc.cmd_snapshot([Path("test_boundary.py")], tc.DEFAULT_SNAPDIR)
    monkeypatch.setattr(tc, "_run_one", lambda *args, **kwargs: (tc.INCONCLUSIVE, "fixture"))
    with pytest.raises(ValueError, match="cannot include its proof test sources"):
        tc.verify([(KEY, EXCLUSION)], controls={KEY: CONTROL})
