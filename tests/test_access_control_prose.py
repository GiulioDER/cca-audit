"""The prose must ask an access-control fix for the route proof `tautology verify` enforces.

The fixer writes the test from audit-fix.md Step 4 (or the Codex SKILL.md), the security auditor
names the route in its finding, and the architect judges the proof. If any of them still accepts a
handler call, the agent writes the test the tool then reads UNPROVEN, or a reviewer passes one.
Red proof (2026-12-11): the four prompt files were put back to their text at d06dc98, before
this rule, and every test here failed at the assert its docstring names (AssertionError, no
collection or fixture error); the files were then restored and the tests passed.
"""
from __future__ import annotations

import pathlib

import pytest

from cca_checks.plugin.tools import cca_tautology_check as tc

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "cca_checks" / "plugin"
PIPELINE = (PLUGIN / "commands" / "audit-fix.md").read_text(encoding="utf-8")
CODEX = (PLUGIN / "codex" / "cca-audit" / "SKILL.md").read_text(encoding="utf-8")
SECURITY = (PLUGIN / "agents" / "cca-security-auditor.md").read_text(encoding="utf-8")
ARCHITECT = (PLUGIN / "agents" / "cca-architect-reviewer.md").read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _section(text: str, start: str, end: str) -> str:
    i = text.find(start)
    assert i >= 0, f"no {start!r}"
    j = text.find(end, i + len(start))
    return _flat(text[i:j if j >= 0 else len(text)])


def test_step_4_asks_for_a_routed_request_as_a_second_user_and_a_control():
    """Invariant: Step 4 tells the fixer to request the route as a refused user, with the
    owner's request as a control, and to leave the fix unproven without a route harness.
    Failure caught: a fixer following Step 4 writes a handler call the tool refuses.
    Red: run before the Step 4 paragraph existed; failed at the first assert."""
    step4 = _section(PIPELINE, "## Step 4", "## Step 5")
    assert "proved through the real route, as a second user" in step4
    assert "calls the handler directly" in step4
    assert "control test makes the same request as the owner" in step4
    assert "never passed" in step4


def test_step_5_6_names_every_flag_the_tool_requires():
    """Invariant: Step 5.6 documents each declaration flag and the UNPROVEN verdict.
    Failure caught: a flag the tool requires that the command never names, so every
    access-control run fails L5.6.
    Red: run before the Step 5.6 text existed; failed at the flag assert ('--route')."""
    step56 = _section(PIPELINE, "## Step 5.6", "## Step 6")
    for name in tc.ACCESS_FIELDS:
        assert f"--{name} FIX-003=" in step56, name
    assert f"`{tc.UNPROVEN}`" in step56
    assert "against the pre-fix code" in step56 and "against the fixed code" in step56


@pytest.mark.parametrize("name,text", [
    ("architect gate in audit-fix.md", _section(PIPELINE, "## Step 6", "## Step 7")),
    ("cca-architect-reviewer.md", _flat(ARCHITECT)),
], ids=["audit-fix.md", "architect"])
def test_the_architect_revises_an_unproven_or_handler_level_proof(name, text):
    """Invariant: the architect returns REVISE for an UNPROVEN proof and for a handler call.
    Failure caught: a reviewer approving the proof the tool refused.
    Red: run before the architect text existed; failed at the UNPROVEN assert in both cases."""
    assert "UNPROVEN" in text, name
    assert "handler directly" in text, name


def test_the_security_auditor_names_the_route_and_the_refused_user():
    """Invariant: an access-control finding carries the route and the user to refuse, which the
    fixer's test needs.
    Red: run before the security auditor paragraph existed; failed at the first assert."""
    text = _flat(SECURITY)
    assert "names the routed entry point" in text
    assert "the user who must be refused" in text


def test_codex_asks_for_the_same_proof():
    """Invariant: the Codex skill names the same four flags and the UNPROVEN outcome.
    Red: run before the Codex sentence existed; failed at the flag assert ('--route')."""
    text = _flat(CODEX)
    for name in tc.ACCESS_FIELDS:
        assert f"`--{name}`" in text, name
    assert "UNPROVEN" in text
