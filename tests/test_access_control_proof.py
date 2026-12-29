"""The red proof of an access-control fix must request the real route, as a second user.

A test that calls the handler directly passes with and without an authorization check that
lives in the route, its middleware or its decorator, so for an `access-control` finding
`tautology verify` asks for more than a test that was red: the route the test requests, the
user who must be refused (`--intruder`), the user who owns the resource (`--owner`), and a
control test (`--control`) where the owner makes the same request and succeeds, before and
after the fix. A proof that cannot show this reads UNPROVEN, which fails L5.6 as INCONCLUSIVE
does.

These tests drive the tool against a real package with a real route table, since the check
is about executing code. Each test's docstring names the mutation it was shown red against:
on 2026-12-11 each mutation was applied alone to `cca_tautology_check.py`, its tests run,
and the file restored, every named test failing at the assert its docstring gives.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import (
    append_ledger,
    findings_output,
    plan_output,
    verdicts_output,
    write_output,
)

from cca_checks import pipeline_state as ps
from cca_checks import run_record, run_start
from cca_checks.plugin.tools import cca_tautology_check as tc

ROUTER = '''\
ORDERS = {{1: {{"owner": "alice", "item": "book"}}}}
SESSIONS = {{"alice-token": "alice", "bob-token": "bob"}}


def show_order(user, order_id):
{body}


ROUTES = {{("GET", "/orders/"): show_order}}


def request(method, path, token):
    """The routed entry point: session lookup, then the route table, then the handler."""
    user = SESSIONS.get(token)
    if user is None:
        return 401, None
    prefix, _, ident = path.rpartition("/")
    return ROUTES[(method, prefix + "/")](user, int(ident))
'''

#: The defect: any signed-in user reads any order.
OPEN = '    return 200, ORDERS[order_id]'
#: The fix: only the order's owner reads it.
OWNER_ONLY = ('    if ORDERS[order_id]["owner"] != user:\n'
              '        return 403, None\n'
              '    return 200, ORDERS[order_id]')
#: An over-broad fix: nobody reads any order, so the intruder is refused for the wrong reason.
NOBODY = '    return 403, None'
#: A pre-fix handler broken for everyone, so a refusal test is red for a reason that is not
#: authorization.
BROKEN = '    return 500, None'

TESTS = '''\
from app import request, show_order


def test_bob_is_refused_alices_order():
    bob_token = "bob-token"
    assert request("GET", "/orders/1", bob_token)[0] == 403


def test_alice_reads_her_order():
    alice_token = "alice-token"
    assert request("GET", "/orders/1", alice_token)[0] == 200


def test_handler_refuses_bob():
    bob = "bob"
    assert show_order(bob, 1)[0] == 403
'''

DENY = "test_app.py::test_bob_is_refused_alices_order"
CONTROL = "test_app.py::test_alice_reads_her_order"
DIRECT = "test_app.py::test_handler_refuses_bob"


def _route(body: str) -> str:
    return ROUTER.format(body=body)


@pytest.fixture
def proj(tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text(_route(OPEN), encoding="utf-8")
    (tmp_path / "test_app.py").write_text(TESTS, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _fix(proj: Path, body: str, before: str = OPEN) -> None:
    (proj / "app.py").write_text(_route(before), encoding="utf-8")
    tc.cmd_snapshot([Path("app.py")], tc.DEFAULT_SNAPDIR)
    (proj / "app.py").write_text(_route(body), encoding="utf-8")


def _declared(**over) -> dict[str, dict[str, str]]:
    decl = {"route": "/orders/", "intruder": "bob", "owner": "alice", "control": CONTROL}
    decl.update(over)
    return {"FIX-001": decl}


def _judge(nodeid: str, decls: dict) -> tc.ProofResult:
    results = tc.verify([("FIX-001", nodeid)])
    [judged] = tc.judge_access(results, decls, {"FIX-001"})
    return judged


def test_a_route_proof_with_a_passing_owner_control_is_red(proj):
    """Invariant: a refusal through the route, red before the fix, with the owner's same
    request passing before and after it, stays RED and carries what it showed.
    Failure caught: the rule refusing the one shape of proof it asks for.
    Mutation: `judge_access` dropping `access` from the result; failed at the `access` assert."""
    _fix(proj, OWNER_ONLY)
    judged = _judge(DENY, _declared())
    assert judged.verdict == tc.RED, judged.detail
    assert judged.access == {"route": "/orders/", "intruder": "bob", "owner": "alice",
                             "control": CONTROL}


def test_an_access_control_proof_without_a_route_is_unproven(proj):
    """Invariant: an access-control proof that declares no route, principals or control is
    UNPROVEN, however red its test was; this is how a target with no route harness reports.
    Failure caught: a red test of an access-control fix accepted on its red state alone.
    Mutation: `judge_access` keeping a proof with no declaration as it came; failed at the
    verdict assert ('RED' == 'UNPROVEN')."""
    _fix(proj, OWNER_ONLY)
    judged = _judge(DENY, {})
    assert judged.verdict == tc.UNPROVEN
    assert "--route" in judged.detail and "--control" in judged.detail


def test_a_direct_handler_call_is_unproven_even_when_red(proj):
    """Invariant: the refusal test must request the declared route; one that calls the
    handler is UNPROVEN.
    Failure caught: the reviewer's case, a handler-level test certified as the proof of a
    route-level check.
    Mutation: dropping the route from the refusal test's source check; failed at the verdict
    assert ('RED' == 'UNPROVEN')."""
    _fix(proj, OWNER_ONLY)
    assert tc.verify([("FIX-001", DIRECT)])[0].verdict == tc.RED   # red, and still not proof
    judged = _judge(DIRECT, _declared())
    assert judged.verdict == tc.UNPROVEN
    assert "/orders/" in judged.detail


def test_a_fix_that_refuses_everyone_is_unproven(proj):
    """Invariant: the owner's control must pass after the fix.
    Failure caught: an over-broad fix (deny all) whose intruder test is red, then green.
    Mutation: skipping the control run on the fixed tree; failed at the verdict assert."""
    _fix(proj, NOBODY)
    judged = _judge(DENY, _declared())
    assert judged.verdict == tc.UNPROVEN
    assert "after the fix" in judged.detail


def test_a_route_broken_for_everyone_before_the_fix_is_unproven(proj):
    """Invariant: the owner's control must pass before the fix too, so the red state is the
    missing authorization and not a request that never worked.
    Failure caught: a refusal test red only because the pre-fix route failed for every user.
    Mutation: skipping the control run against the pre-fix tree; failed at the verdict
    assert."""
    _fix(proj, OWNER_ONLY, before=BROKEN)
    judged = _judge(DENY, _declared())
    assert judged.verdict == tc.UNPROVEN
    assert "before the fix" in judged.detail


@pytest.mark.parametrize("over,needle", [
    ({"owner": "bob"}, "two different users"),
    ({"control": DENY}, "its own test"),
    ({"intruder": "carol"}, "carol"),
    ({"owner": "dave"}, "dave"),
], ids=["same-user", "control-is-the-proof", "intruder-not-in-test", "owner-not-in-control"])
def test_a_declaration_the_tests_do_not_bear_out_is_unproven(proj, over, needle):
    """Invariant: the two principals differ, the control is another test, the refusal test
    names the intruder and the control names the owner.
    Failure caught: a declaration naming users the tests never use.
    Mutations, each applied alone: `if intruder == owner` made `if False`, and the same-user
    case failed at the reason assert (the control never names 'bob'); `if control ==
    result.nodeid` made `if False`, and the control-is-the-proof case failed at the reason assert
    (the control did not pass before the fix); the user dropped from the source check, and both
    not-in-test cases failed at the verdict assert ('RED' == 'UNPROVEN')."""
    _fix(proj, OWNER_ONLY)
    judged = _judge(DENY, _declared(**over))
    assert judged.verdict == tc.UNPROVEN
    assert needle in judged.detail


def test_a_proof_of_another_class_is_judged_as_before(proj):
    """Invariant: a proof whose key is not an access-control finding and declares nothing keeps
    its verdict.
    Failure caught: the rule spreading to every fix and failing runs that owe it nothing.
    Mutation: `judge_access` treating every proof as access-control; failed at the equality
    assert."""
    _fix(proj, OWNER_ONLY)
    results = tc.verify([("FIX-001", DIRECT)])
    assert tc.judge_access(results, {}, set()) == results


def _through_l5(repo: Path, defect_class: str):
    state = run_start.start("STANDARD", root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": 1},
                      output=findings_output(repo, 1, priorities={"F-1": "P1"},
                                             classes={"F-1": defect_class}), root=repo)
    append_ledger(repo, state.run_id, 1)
    run_record.record("L2.5", counts={"confirmed": 1, "fp": 0, "uncertain": 0, "duplicate": 0},
                      output=verdicts_output(repo, confirmed=1), root=repo)
    run_record.record("L2.6", source="tool", root=repo)
    run_record.record("L3", counts={"to_fix": 1, "deferred": 0}, output=plan_output(repo, to_fix=1),
                      root=repo)
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    run_record.record("L4", fixes=1, output=write_output(repo, [
                {"fix_id": "FIX-001", "finding": "F-1", "files": ["app.py"],
                 "sibling_patterns": [], "sibling_reason": "one route"}]), root=repo)
    run_record.record("L5", root=repo)
    run_record.record("L5.4", source="tool", root=repo)
    return state


def _red(proofs, snapdir, extra=None):
    return [tc.ProofResult("FIX-001", "t::a", tc.RED, "")]


def test_record_fails_l5_6_for_an_access_control_fix_proved_without_its_route(
        git_repo, monkeypatch):
    """Invariant: `verify --record` finds the access-control findings from the run's own L2
    and L4, so a red proof of their fix with no route declared fails L5.6 and the command.
    Failure caught: the rule applied only when the agent volunteers a `--route`.
    Mutation: `_access_control_keys` returning an empty set; failed at `assert code == 1`
    (0 == 1)."""
    state = _through_l5(git_repo, "access-control")
    monkeypatch.setattr(tc, "verify", _red)
    monkeypatch.chdir(git_repo)
    code = tc.main(["verify", "--proof", "FIX-001=t::a", "--record"])
    assert code == 1
    loaded = ps.load(git_repo)
    assert loaded is not None
    assert loaded.layers["L5.6"]["status"] == "failed"
    assert "1 unproven" in loaded.layers["L5.6"]["detail"]
    saved = json.loads((git_repo / ".claude" / "audits" / "runs" / state.run_id
                        / "L5.6.json").read_text(encoding="utf-8"))
    assert saved[0]["verdict"] == tc.UNPROVEN


def test_record_keeps_a_logic_error_fix_red_without_a_route(git_repo, monkeypatch):
    """Invariant: a fix of another defect class needs no route; its RED proof records L5.6 done.
    Failure caught: every P1 held to the access-control rule.
    Mutation: `_access_control_keys` returning every L4 fix id; failed at `== 0` (1 == 0)."""
    _through_l5(git_repo, "logic-error")
    monkeypatch.setattr(tc, "verify", _red)
    monkeypatch.chdir(git_repo)
    assert tc.main(["verify", "--proof", "FIX-001=t::a", "--record"]) == 0
    loaded = ps.load(git_repo)
    assert loaded is not None
    assert loaded.layers["L5.6"]["status"] == "done"


def test_the_saved_proof_names_its_route_and_users(git_repo, monkeypatch):
    """Invariant: runs/<run_id>/L5.6.json keeps the route, the two users and the control of an
    access-control proof, so the architect and the bug ledger can read what it showed.
    Mutation: `_save_proofs` not copying `access`; failed at the equality assert."""
    state = _through_l5(git_repo, "access-control")
    access = {"route": "/orders/", "intruder": "bob", "owner": "alice", "control": "t::c"}
    seen = {}

    def judged(results, decls, keys, snapdir=tc.DEFAULT_SNAPDIR):
        seen.update(decls=decls, keys=keys)
        return [tc.ProofResult("FIX-001", "t::a", tc.RED, "", access=access)]

    monkeypatch.setattr(tc, "verify", _red)
    monkeypatch.setattr(tc, "judge_access", judged)
    monkeypatch.chdir(git_repo)
    assert tc.main(["verify", "--proof", "FIX-001=t::a", "--route", "FIX-001=/orders/",
                    "--intruder", "FIX-001=bob", "--owner", "FIX-001=alice",
                    "--control", "FIX-001=t::c", "--record"]) == 0
    assert seen["decls"] == {"FIX-001": access}
    assert "FIX-001" in seen["keys"]
    saved = json.loads((git_repo / ".claude" / "audits" / "runs" / state.run_id
                        / "L5.6.json").read_text(encoding="utf-8"))
    assert saved == [{"finding": "FIX-001", "nodeid": "t::a", "verdict": "RED", **access}]
