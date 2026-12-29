import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cca_checks import pyright_check, toolpath
from cca_checks.__main__ import main
from cca_checks.claim import Claim
from cca_checks.pyright_check import (
    DEFINEDNESS_RULES,
    NULLABILITY_RULES,
    RULES_BY_CLAIM,
    TYPE_RULES,
    run_pyright,
    verdict_for_claim,
)


def diag(line_1based, rule, msg="boom"):
    """Build a synthetic pyright diagnostic. pyright's range.start.line is 0-indexed."""
    return {"range": {"start": {"line": line_1based - 1}}, "rule": rule, "message": msg}


def claim(claim_type="definedness", line=7):
    return Claim("F-1", "svc.py", line, claim_type)


@pytest.fixture(autouse=True)
def _svc_py(tmp_path, monkeypatch):
    """A real svc.py, one function per line, so each line is its own enclosing span.

    A refutation needs the span (DOC-001): these tests used to name a file that did not
    exist, which only refuted because a span failure was silently skipped.
    """
    (tmp_path / "svc.py").write_text("".join(f"def f{i}(): pass\n" for i in range(1, 121)),
                                     encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def test_rule_sets_are_pairwise_disjoint():
    assert not DEFINEDNESS_RULES & NULLABILITY_RULES
    assert not DEFINEDNESS_RULES & TYPE_RULES
    assert not NULLABILITY_RULES & TYPE_RULES


def test_rules_by_claim_covers_the_three_claim_types():
    assert set(RULES_BY_CLAIM) == {"definedness", "nullability", "type"}


def test_matching_rule_at_line_confirms():
    diags = [diag(7, "reportUndefinedVariable", "\"RISK_CAP\" is not defined")]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "CONFIRMED"
    assert v.source == "pyright"
    assert "reportUndefinedVariable" in v.evidence
    assert "is not defined" in v.evidence


@pytest.mark.parametrize(("end_line", "end_col", "cited_line", "expected"), [
    (2, 0, 3, "UNCERTAIN"),
    (2, 1, 3, "CONFIRMED"),
    (2, 0, 2, "CONFIRMED"),
    (1, 0, 2, "CONFIRMED"),
    (2, None, 3, "CONFIRMED"),
], ids=["zero-column-end", "positive-column-end", "covered-line", "empty-range", "legacy-end"])
def test_claim_verdict_uses_end_exclusive_diagnostic_lines(
    tmp_path, end_line, end_col, cited_line, expected,
):
    """At 64823d43 the excluded terminal line returned CONFIRMED where UNCERTAIN was expected."""
    src = tmp_path / "multiline.py"
    src.write_text("def f():\n    value = 1\n    return value\n", encoding="utf-8")
    end = {"line": end_line}
    if end_col is not None:
        end["character"] = end_col
    diagnostic = {
        "range": {"start": {"line": 1, "character": 0}, "end": end},
        "rule": "reportUndefinedVariable",
        "message": "fixture",
    }
    verdict = verdict_for_claim(
        Claim("F-1", str(src), cited_line, "definedness"), [diagnostic], DEFINEDNESS_RULES,
    )
    assert verdict.verdict == expected
    if expected == "UNCERTAIN":
        assert "enclosing scope" in verdict.evidence


def test_matching_rule_on_a_different_line_does_not_confirm():
    diags = [diag(99, "reportUndefinedVariable")]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "FALSE_POSITIVE"


def test_unexpected_rule_at_the_line_escalates_rather_than_refuting():
    # pyright sees *something* here, just not what we asked about. Never refute blind:
    # a renamed rule must cost us a confirmation, not produce a false negative.
    diags = [diag(7, "reportSelfClsParameterName")]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"
    assert v.source == "pyright"
    assert "reportSelfClsParameterName" in v.evidence


def test_clean_line_refutes_a_definedness_claim():
    v = verdict_for_claim(claim(), [], DEFINEDNESS_RULES)
    assert v.verdict == "FALSE_POSITIVE"
    assert v.source == "pyright"


def test_definedness_refutation_evidence_is_unchanged_from_v3_0():
    v = verdict_for_claim(claim(), [], DEFINEDNESS_RULES)
    assert v.evidence == "pyright: no undefined-symbol diagnostic @ svc.py:7"


def test_missing_pyright_escalates_to_llm():
    v = verdict_for_claim(claim(), None, DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"
    assert v.source == "llm"
    assert "unavailable" in v.evidence


# An in-rule-set diagnostic whose location cannot be read must ESCALATE, not
# refute. These two cases previously returned FALSE_POSITIVE: the diagnostic was
# silently dropped, and the resulting emptiness was then read as "pyright was
# silent" -- i.e. a diagnostic that positively exists became evidence that nothing
# is wrong. That is the inverse of the escalate-don't-drop policy the codebase
# applies in `hits_in_span` and `pyright_is_blind_at`, and it sat on the refutation
# path. The "does not crash" guarantee these tests were written for still holds.

def test_null_range_escalates_rather_than_refuting():
    diags = [{"range": None, "rule": "reportUndefinedVariable", "message": "m"}]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"
    assert "location could not be determined" in v.evidence


def test_missing_range_key_escalates_rather_than_refuting():
    diags = [{"rule": "reportUndefinedVariable", "message": "m"}]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"
    assert "location could not be determined" in v.evidence


def test_unreadable_diagnostic_outside_the_rule_set_still_refutes():
    # The escalation above is scoped to rules we care about. A malformed
    # diagnostic under an unrelated rule carries no evidence about this claim and
    # must not block an otherwise-clean refutation.
    diags = [{"range": None, "rule": "reportUnusedImport", "message": "m"}]
    v = verdict_for_claim(claim(), diags, DEFINEDNESS_RULES)
    assert v.verdict == "FALSE_POSITIVE"


def test_matched_diagnostic_missing_message_still_confirms_with_evidence():
    # _diag_at matches on `rule` alone; a diagnostic missing `message` must not
    # crash `hit['message']` and must still produce a non-empty artifact (the
    # rule name + location alone are sufficient evidence).
    diags = [{"range": {"start": {"line": 6}}, "rule": "reportOptionalMemberAccess"}]
    v = verdict_for_claim(claim("nullability"), diags, NULLABILITY_RULES)
    assert v.verdict == "CONFIRMED"
    assert v.source == "pyright"
    assert v.evidence.strip()
    assert "reportOptionalMemberAccess" in v.evidence


@pytest.mark.parametrize("rule", sorted(NULLABILITY_RULES))
def test_every_nullability_rule_confirms_a_nullability_claim(rule):
    diags = [diag(7, rule)]
    v = verdict_for_claim(claim("nullability"), diags, NULLABILITY_RULES)
    assert v.verdict == "CONFIRMED"


@pytest.mark.parametrize("rule", sorted(TYPE_RULES))
def test_every_type_rule_confirms_a_type_claim(rule):
    diags = [diag(7, rule)]
    v = verdict_for_claim(claim("type"), diags, TYPE_RULES)
    assert v.verdict == "CONFIRMED"


# --- run_pyright crash-path cascade (CRITICAL 1: a crashed/garbled pyright must
# never be read as "ran clean" -- that silence is what licenses a FALSE_POSITIVE) ---

class FakeCompletedProcess:
    def __init__(self, stdout, returncode=0):
        self.stdout = stdout
        self.returncode = returncode


def _patch_run(monkeypatch, stdout, returncode=0):
    """Fake the pyright process and the lookup that finds it, so no install is needed.

    Red, 2026-12-29, at 97e89f4 with pyright off PATH: without the lookup,
    `test_run_pyright_returns_empty_list_when_genuinely_clean` and
    `test_run_pyright_still_returns_empty_list_with_valid_payload` failed on `None == []`.
    """
    monkeypatch.setattr(pyright_check, "resolve_tool", lambda *_: "pyright")
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: FakeCompletedProcess(stdout, returncode)
    )


def _clean_payload():
    return {"version": "1.1.411", "summary": {"filesAnalyzed": 1, "errorCount": 0,
            "warningCount": 0, "informationCount": 0}, "generalDiagnostics": []}


def test_windows_batch_launcher_leaves_claim_uncertain(monkeypatch, capsys, tmp_path):
    """At 0b3fe19 the false positive verdict failed the uncertain assertion."""
    monkeypatch.setattr(toolpath, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(pyright_check, "resolve_tool", lambda *_: str(tmp_path / "pyright.BaT"))
    process = Mock(return_value=FakeCompletedProcess(json.dumps(_clean_payload())))
    monkeypatch.setattr(subprocess, "run", process)

    assert main(["check", "--file", "svc.py", "--line", "7", "--claim-type", "definedness",
                 "--finding-id", "F-1"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "UNCERTAIN"
    process.assert_not_called()


@pytest.mark.parametrize(("payload", "code"), [
    ([], 0),
    ({"version": "1.1.411", "summary": {"filesAnalyzed": 1}}, 0),
    (_clean_payload(), 2),
], ids=["non-object", "missing-diagnostics", "tool-failure"])
def test_invalid_pyright_response_leaves_claim_uncertain(monkeypatch, capsys, payload, code):
    """At v0.21.0 the first case raised AttributeError and the other two refuted F-1."""
    _patch_run(monkeypatch, json.dumps(payload), code)
    assert main(["check", "--file", "svc.py", "--line", "7", "--claim-type", "definedness",
                 "--finding-id", "F-1"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "UNCERTAIN"


def test_run_pyright_returns_none_on_empty_stdout(monkeypatch):
    _patch_run(monkeypatch, "")
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_none_on_unparseable_stdout(monkeypatch):
    _patch_run(monkeypatch, "not json")
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_none_when_zero_files_analyzed(monkeypatch):
    import json as _json
    _patch_run(monkeypatch, _json.dumps(
        {"summary": {"filesAnalyzed": 0}, "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_none_when_summary_missing(monkeypatch):
    import json as _json
    _patch_run(monkeypatch, _json.dumps({"generalDiagnostics": []}))
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_empty_list_when_genuinely_clean(monkeypatch):
    import json as _json
    _patch_run(monkeypatch, _json.dumps(
        _clean_payload()
    ))
    result = run_pyright("whatever.py")
    assert result == []
    assert result is not None


def test_run_pyright_returns_none_on_timeout(monkeypatch):
    """Red, 2026-12-29: with the `TimeoutExpired` handler of `_run_pyright_with_config` returning
    `[]` and pyright off PATH, failed on `[] is None`; without the lookup it passed."""
    monkeypatch.setattr(pyright_check, "resolve_tool", lambda *_: "pyright")
    def raise_timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd="pyright", timeout=120)
    monkeypatch.setattr(subprocess, "run", raise_timeout)
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_none_when_binary_missing(monkeypatch):
    """Red, 2026-12-29: with the `OSError` handler of `_run_pyright_with_config` returning
    `[]` and pyright off PATH, failed on `[] is None`; without the lookup it passed."""
    monkeypatch.setattr(pyright_check, "resolve_tool", lambda *_: "pyright")
    def raise_fnf(*a, **k):
        raise FileNotFoundError("pyright not found")
    monkeypatch.setattr(subprocess, "run", raise_fnf)
    assert run_pyright("whatever.py") is None


def test_crashed_pyright_escalates_definedness_claim_not_refutes(monkeypatch):
    """Composition test: a definedness claim whose run_pyright crashed (None)
    must yield UNCERTAIN, never FALSE_POSITIVE -- a wrong refutation drops a
    real bug."""
    _patch_run(monkeypatch, "")
    diags = run_pyright("whatever.py")
    assert diags is None
    v = verdict_for_claim(claim("definedness"), diags, DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"
    assert v.verdict != "FALSE_POSITIVE"
    assert v.source == "llm"


def test_run_pyright_returns_none_when_summary_is_not_dict(monkeypatch):
    """Guard against AttributeError when summary is a non-dict value."""
    import json as _json
    # Test with summary as a string
    _patch_run(monkeypatch, _json.dumps(
        {"summary": "not a dict", "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None
    # Test with summary as a list
    _patch_run(monkeypatch, _json.dumps(
        {"summary": [1, 2], "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None
    # Test with summary as an int
    _patch_run(monkeypatch, _json.dumps(
        {"summary": 5, "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None


def test_run_pyright_returns_none_when_files_analyzed_is_string(monkeypatch):
    """Guard against TypeError when filesAnalyzed is a string, not int."""
    import json as _json
    # filesAnalyzed as string "1" should not trigger TypeError
    _patch_run(monkeypatch, _json.dumps(
        {"summary": {"filesAnalyzed": "1"}, "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None
    # filesAnalyzed as string "0" should also return None
    _patch_run(monkeypatch, _json.dumps(
        {"summary": {"filesAnalyzed": "0"}, "generalDiagnostics": []}
    ))
    assert run_pyright("whatever.py") is None


def test_run_pyright_still_returns_empty_list_with_valid_payload(monkeypatch):
    """Verify that valid payloads still work as expected."""
    import json as _json
    _patch_run(monkeypatch, _json.dumps(
        _clean_payload()
    ))
    result = run_pyright("whatever.py")
    assert result == []
    assert result is not None


def test_diags_at_skips_non_dict_elements():
    # A generalDiagnostics list carrying non-dict entries (malformed / version-shifted
    # pyright output) must not crash: bad entries are skipped, the valid one matches.
    from cca_checks.pyright_check import _diags_at
    diags = [None, "oops", 123, {"range": {"start": {"line": 0}}}]
    assert _diags_at(diags, 1) == [{"range": {"start": {"line": 0}}}]


def test_verdict_for_claim_survives_malformed_diag_element():
    # verdict_for_claim must not raise AttributeError on a non-dict diagnostic;
    # it returns a Verdict instead of crashing the CLI.
    c = Claim("BUG-1", "f.py", 1, "definedness")
    v = verdict_for_claim(c, [None, "x"], DEFINEDNESS_RULES)
    assert v.finding_id == "BUG-1"
    assert v.verdict in ("CONFIRMED", "FALSE_POSITIVE", "UNCERTAIN")


def test_definedness_silence_on_an_unparsable_file_escalates(tmp_path):
    """Invariant: a definedness refutation needs the enclosing span, so silence in a file
    `ast.parse` rejects escalates instead of refuting.

    Failure mode: `enclosing_span` raising set lo = hi = None, the span-wide check was
    skipped, and silence at the cited line became a tool-backed FALSE_POSITIVE that fp-check
    may not overturn, although pyright reported the name one line away (DOC-001, run
    20261120T201246Z).
    Red: this node against the pre-fix pyright_check.py; FALSE_POSITIVE != UNCERTAIN.
    """
    src = tmp_path / "bad.py"
    src.write_text("def f():\n    x = 1\n    return RISK_CAP\n\n\ndef g(:\n    pass\n",
                   encoding="utf-8")
    v = verdict_for_claim(Claim("F-1", str(src), 2, "definedness"),
                          [diag(3, "reportUndefinedVariable")], DEFINEDNESS_RULES)
    assert v.verdict == "UNCERTAIN"


_OPTIONAL_UPPER = ("import os\n\n\ndef f(name):\n    value: str | None = os.environ.get(name)\n"
                   "    return value.upper(){tail}\n")


@pytest.mark.parametrize("source,claim_type", [
    (_OPTIONAL_UPPER.format(tail="  # pyright: ignore"), "nullability"),
    ("# pyright: reportOptionalMemberAccess=false\n" + _OPTIONAL_UPPER.format(tail=""),
     "nullability"),
    ("# pyright: basic\n\n\ndef charge(user):\n    return user.card.token\n", "type"),
])
def test_a_pyright_comment_in_the_audited_file_escalates_its_silence(tmp_path, source,
                                                                      claim_type):
    """Invariant: pyright's silence refutes only a file that cannot have silenced it.

    Failure mode: `enableTypeIgnoreComments: false` disables only `# type: ignore`, so a
    `# pyright: ignore` on the line, a file-level rule switch or `# pyright: basic` (which
    also defeats the strict blindness probe, simulated here as not blind) turned a real
    defect into a binding FALSE_POSITIVE (SEC-003, run 20261120T201246Z).
    Red: each case against the pre-fix pyright_check.py; FALSE_POSITIVE != UNCERTAIN.
    """
    src = tmp_path / "svc.py"
    src.write_text(source, encoding="utf-8")
    line = len(source.splitlines())
    v = verdict_for_claim(Claim("F-1", str(src), line, claim_type), [],
                          RULES_BY_CLAIM[claim_type], blind_probe=lambda *_: False)
    assert v.verdict == "UNCERTAIN"


def test_silence_still_refutes_without_a_pyright_comment(tmp_path):
    """Control for the test above: no `# pyright:` comment (one in a string does not count),
    so the same silence still refutes, before and after the fix."""
    source = '"""Docs mention # pyright: ignore."""\n' + _OPTIONAL_UPPER.format(tail="")
    src = tmp_path / "svc.py"
    src.write_text(source, encoding="utf-8")
    v = verdict_for_claim(Claim("F-1", str(src), len(source.splitlines()), "nullability"), [],
                          NULLABILITY_RULES, blind_probe=lambda *_: False)
    assert v.verdict == "FALSE_POSITIVE"
