"""The Codex plaintext prompt gate is explicit about its attestation boundary."""

import json

import pytest
from conftest import findings_output, verdicts_output, write_output

from cca_checks import dispatch_receipts as dr
from cca_checks import pipeline_state as ps
from cca_checks import run_brief, run_close, run_record, run_start
from cca_checks.__main__ import main

ROLES = ["code_auditor", "bug_auditor", "security_auditor"]
BLOCK = "LOCAL AUDITOR MEMORY\nBUG cca-audit:abc:NUM-001 [exact] app.py run: historical bug\n"


def prepared(repo, mode="DIFF"):
    state = run_start.start("FAST", mode=mode, no_fix=True, client="codex", auditors=ROLES, root=repo)
    run = repo / ".claude/audits/runs" / state.run_id
    (run / run_brief.LOCAL_PRIOR).write_text(json.dumps({"status": "ok", "block": BLOCK}),
                                       encoding="utf-8")
    prompt = repo / ".claude/audits/prompt.txt"
    prompt.write_text("Audit the diff.\n" + BLOCK, encoding="utf-8")
    if mode == "HUNT":
        run_record.record("L0.4", detail="PASS", root=repo)
    return state, run, prompt


@pytest.mark.parametrize("mode", ["DIFF", "HUNT"])
def test_l1_requires_every_declared_dispatch(git_repo, mode):
    """Red 2026-10-28: replace dispatch_receipts.require(...) with None in record.

    Intended failure: DID NOT RAISE RecordRefused for an unchecked final auditor.
    This checks coverage of every declared role even when the brief exists.
    """
    _, _, prompt = prepared(git_repo, mode)
    for role in ROLES[:-1]:
        dr.check(role, str(prompt), git_repo)
    with pytest.raises(ps.RecordRefused, match="check-dispatch receipts"):
        run_record.record("L1", output=write_output(git_repo), root=git_repo)


@pytest.mark.parametrize("prompt_text", ["Audit the diff.", "LOCAL AUDITOR MEMORY\n"])
def test_cli_checks_the_shared_prompt_rules(git_repo, capsys, prompt_text):
    """Red 2026-10-28: replace core.dispatch_reasons(...) in dispatch_receipts.check with [].

    Intended failure: assert code == 2, actual 0, for absent heading or missing id.
    The CLI must refuse before it writes a receipt.
    """
    _, run, prompt = prepared(git_repo)
    prompt.write_text(prompt_text, encoding="utf-8")
    code = main(["pipeline", "check-dispatch", "--role", "bug_auditor",
                 "--prompt-file", str(prompt), "--root", str(git_repo)])
    assert code == 2
    assert json.loads(capsys.readouterr().err)["refused"] == "check-dispatch"
    assert not (run / "dispatch-bug-auditor.json").exists()


@pytest.mark.parametrize("changed", ["prompt", "brief", "tree", "run", "role"])
def test_l1_rejects_changed_dispatch_inputs(git_repo, changed):
    """Red 2026-10-28: replace the final mismatch condition in dispatch_receipts.require with False.

    Intended failure: DID NOT RAISE RecordRefused after changing prompt bytes, brief
    bytes, source tree, receipt run identity or receipt role. The old receipt survives.
    """
    _, run, prompt = prepared(git_repo)
    for role in ROLES:
        dr.check(role, str(prompt), git_repo)
    if changed == "prompt":
        prompt.write_text(prompt.read_text(encoding="utf-8") + "changed", encoding="utf-8")
    elif changed == "brief":
        with (run / run_brief.LOCAL_PRIOR).open("a", encoding="utf-8") as stream:
            stream.write("\n")
    elif changed == "tree":
        (git_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    else:
        path = run / "dispatch-code-auditor.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipt["run_id" if changed == "run" else "role"] = "different"
        path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ps.RecordRefused, match="stale or mismatched"):
        run_record.record("L1", output=write_output(git_repo), root=git_repo)


def test_codex_cli_persists_scope_and_closes_with_brief_ids(git_repo, capsys):
    """Red 2026-10-28: replace client=a.client with client=None at the CLI start boundary.

    Intended failure: assert start code == 0, actual 2, because auditor flags need
    the Codex client. Green also exercises serialized scope and the real close summary.
    """
    args = ["pipeline", "start", "--tier", "FAST", "--client", "codex", "--no-fix",
            "--root", str(git_repo)]
    for role in ROLES:
        args += ["--auditor", role]
    assert main(args) == 0
    capsys.readouterr()
    state = ps.load(git_repo)
    assert state.client == "codex" and state.auditors == [r.replace("_", "-") for r in ROLES]
    run = git_repo / ".claude/audits/runs" / state.run_id
    (run / run_brief.LOCAL_PRIOR).write_text(json.dumps({"status": "ok", "block": BLOCK}),
                                       encoding="utf-8")
    prompt = git_repo / ".claude/audits/prompt.txt"
    prompt.write_text(BLOCK, encoding="utf-8")
    for role in ROLES:
        assert main(["pipeline", "check-dispatch", "--role", role,
                     "--prompt-file", str(prompt), "--root", str(git_repo)]) == 0
    run_record.record("L1", output=write_output(git_repo), root=git_repo)
    run_record.record("L2", counts={"unique": 0}, output=findings_output(git_repo), root=git_repo)
    run_record.record("L2.5", counts={"confirmed": 0, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(git_repo), root=git_repo)
    run_close.close(git_repo)
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    assert summary["client"] == "codex" and summary["auditors"] == state.auditors
    assert summary["prior_block"]["exact"] == 1
    assert summary["prior_brief"]["ids"] == ["cca-audit:abc:NUM-001"]


@pytest.mark.parametrize("roles", [[], ["bug_auditor"], ROLES + ["bug_auditor"]])
def test_codex_start_requires_a_complete_unique_core_scope(git_repo, roles):
    """Red 2026-10-28: replace the scope validation call in pipeline_state.start with auditors or [].

    Intended failure: DID NOT RAISE RecordRefused for missing, incomplete or duplicate
    core dispatch lists. An empty declared scope must not satisfy all receipts vacuously.
    """
    with pytest.raises(ps.RecordRefused, match="auditor"):
        run_start.start("FAST", client="codex", auditors=roles, root=git_repo)


def test_external_prompt_is_refused(git_repo):
    """Red 2026-10-28: replace _prompt's containment check with False.

    Intended failure: DID NOT RAISE ValueError when a correctly briefed prompt lives
    outside the checkout audit directory. Keep preparation outside the source tree.
    """
    prepared(git_repo)
    prompt = git_repo / "prompt.txt"
    prompt.write_text(BLOCK, encoding="utf-8")
    with pytest.raises(ValueError, match="prompt-file must stay"):
        dr.check("bug_auditor", str(prompt), git_repo)


def test_receipt_names_the_codex_thread_that_checked_it(git_repo, monkeypatch):
    """Red 2026-12-05: replace `receipt["session"] = session` in dispatch_receipts.check with pass.

    Intended failure: assert None == 'thread-1'. A SubagentStart hook matches its `session_id`
    (the parent Codex thread) to this field to find the run that launched the auditor.
    """
    _, run, prompt = prepared(git_repo)
    monkeypatch.setenv(dr.SESSION_ENV, "thread-1")
    dr.check("bug_auditor", str(prompt), git_repo)
    receipt = json.loads((run / "dispatch-bug-auditor.json").read_text(encoding="utf-8"))
    assert receipt.get("session") == "thread-1"
    monkeypatch.delenv(dr.SESSION_ENV)
    dr.check("code_auditor", str(prompt), git_repo)
    receipt = json.loads((run / "dispatch-code-auditor.json").read_text(encoding="utf-8"))
    assert "session" not in receipt, "a receipt without a Codex thread must not invent one"


BUG_ROLES = ["code_auditor", "bug_auditor", "security_auditor", "env_validator",
             "cca_stakes_auditor", "cca_data_auditor"]


def test_the_bugs_profile_needs_no_perf_or_doc_auditor_on_a_deep_hunt():
    """Red 2026-12-07: `if profile == "bugs":` in dispatch_receipts.scope became
    `if False:`. Intended failure: `assert refusal("bugs") is None` got "Codex --auditor list
    must include every core auditor for its tier".
    """
    def refusal(*profile):
        try:
            dr.scope("codex", "HUNT", BUG_ROLES, "DEEP", *profile)
        except ValueError as exc:
            return str(exc)
        return None

    assert refusal("bugs") is None
    assert "every core auditor" in (refusal() or "")


@pytest.mark.parametrize("roles", [BUG_ROLES + ["doc_auditor"], BUG_ROLES[:3]],
                         ids=["dropped_auditor_listed", "env_validator_missing"])
def test_the_bugs_profile_refuses_a_roster_it_does_not_name(roles):
    """Red 2026-12-07, two mutations in dispatch_receipts.scope: the `if dropped: raise`
    lines deleted, and `required |= {"env-validator"}` deleted from the bugs branch. Intended
    failure: DID NOT RAISE ValueError, for dropped_auditor_listed and env_validator_missing
    respectively.
    """
    with pytest.raises(ValueError):
        dr.scope("codex", "HUNT", roles, "DEEP", "bugs")


def test_a_bugs_profile_run_records_l1_with_its_own_roster(git_repo):
    """Red 2026-12-07 against the first profile change, before `state.profile` was passed to
    scope in dispatch_receipts.require. Intended failure: `assert refused is None` got "Codex L1
    needs current check-dispatch receipts for every --auditor: Codex --auditor list must include
    every core auditor for its tier".
    """
    state = run_start.start("DEEP", mode="HUNT", no_fix=True, client="codex", auditors=BUG_ROLES[:4],
                            profile="bugs", root=git_repo)
    run = git_repo / ".claude/audits/runs" / state.run_id
    (run / run_brief.LOCAL_PRIOR).write_text(json.dumps({"status": "ok", "block": BLOCK}),
                                       encoding="utf-8")
    prompt = git_repo / ".claude/audits/prompt.txt"
    prompt.write_text("Audit the files.\n" + BLOCK, encoding="utf-8")
    run_record.record("L0.4", detail="PASS", root=git_repo)
    for role in BUG_ROLES[:4]:
        dr.check(role, str(prompt), git_repo)
    try:
        run_record.record("L1", output=write_output(git_repo), root=git_repo)
        refused = None
    except (ps.RecordRefused, ValueError) as exc:
        refused = str(exc)
    assert refused is None
