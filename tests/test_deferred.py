"""Which findings a closed run deferred, and whether the second pass is offered and advised."""

from __future__ import annotations

import json

import pytest
from conftest import closed_parent

from cca_checks import deferred


def _s(run_id="r1", **over):
    s = {"schema": 1, "run_id": run_id, "tier": "STANDARD", "mode": "DIFF", "no_fix": False,
         "base_commit": "b", "commit": "c", "parent": None,
         "completed_utc": "2026-10-11T10:00:00Z", "pool": ["F-1"], "human_pending": 0}
    s.update(over)
    return s


def _f(i, priority="P3"):
    return {"id": f"F-{i}", "priority": priority, "file": "app.py", "line": i, "claim": f"c{i}"}


@pytest.mark.parametrize("over, reason", [
    ({"pool": []}, "nothing was deferred"),
    ({"mode": "DEFERRED"}, "third pass"),
])
def test_these_runs_are_never_offered_a_pass(over, reason):
    """Red 2026-10-11, one per case: mutation the matching `if` deleted in why_not_offered;
    each case failed at `assert offer.offered is False` (True is False)."""
    s = _s(**over)
    offer = deferred.assess(s, [s], [_f(1)] if s["pool"] else [], commit_reachable=True)
    assert offer.offered is False and offer.recommendation is None
    assert reason in offer.reasons[0]


def test_a_no_fix_run_is_offered_its_deferred_pass():
    """No-fix forbids editing in the run it was given to, not in a later deferred run.

    Red 2026-12-09: against 0d0e502 (the no_fix refusal in why_not_offered); failed at
    `assert offer.offered and offer.recommendation == "RUN"` (offered False).
    """
    s = _s(no_fix=True, pool=["F-1"])
    offer = deferred.assess(s, [s], [_f(1, "P2")], commit_reachable=True)
    assert offer.offered and offer.recommendation == "RUN"


def test_any_p1_recommends_run():
    """A no-fix run pools its CONFIRMED P1 findings, and a pool with a P1 is always worth a pass.

    Red 2026-12-09: against 0d0e502 (no P1 rule in assess); failed at
    `assert offer.recommendation == "RUN"` (got SKIP).
    """
    s = _s(pool=["F-1"])
    offer = deferred.assess(s, [s], [_f(1, "P1")], commit_reachable=True)
    assert offer.recommendation == "RUN" and "P1" in offer.reasons[0]


def test_a_closed_deferred_run_says_it_never_offers_a_pass_not_that_its_pool_is_empty():
    """A deferred run cannot defer, so its own pool is always empty; the reason must name what the
    run was, not the empty pool.

    Red 2026-10-11: the order before the fix (the empty-pool check first in why_not_offered);
    failed at `assert "third pass" in offer.reasons[0]` (the reason was "nothing was deferred").
    """
    s = _s("c", mode="DEFERRED", parent="p", pool=[])
    offer = deferred.assess(s, [s], [], commit_reachable=True)
    assert offer.offered is False
    assert "third pass" in offer.reasons[0]


def test_a_pool_a_completed_deferred_run_took_is_not_offered_again():
    """Red 2026-10-11: mutation the loop of consumed_by replaced by `return None`; failed at
    `assert not offer.offered`."""
    parent, child = _s("p"), _s("c", mode="DEFERRED", parent="p", pool=[])
    offer = deferred.assess(parent, [parent, child], [_f(1)], commit_reachable=True)
    assert not offer.offered and "deferred run c already took" in offer.reasons[0]


def test_a_hunt_is_offered_its_deferred_pass_like_any_fixing_run():
    """Red 2026-12-07: mutation the `if summary.get("mode") == "HUNT":` refusal restored in
    why_not_offered; failed at `assert offer.offered and offer.recommendation == "RUN"`."""
    s = _s(mode="HUNT", tier="DEEP", pool=["F-1"])
    offer = deferred.assess(s, [s], [_f(1, "P2")], commit_reachable=True)
    assert offer.offered and offer.recommendation == "RUN"


def test_the_offer_names_the_mode_of_the_run_whose_pool_it_offers():
    """A deferred pass verifies a hunt's pool by the hunt's scope rule, so it must know the mode.

    Red 2026-12-07: mutation `mode=...` dropped from the Offer built in assess; failed at
    `assert offer.to_json()["mode"] == "HUNT"` (None).
    """
    s = _s(mode="HUNT", tier="DEEP", pool=["F-1"])
    offer = deferred.assess(s, [s], [_f(1, "P2")], commit_reachable=True)
    assert offer.to_json()["mode"] == "HUNT"


def test_findings_awaiting_a_human_recommend_skip_even_with_a_p2():
    """Red 2026-10-11: mutation the `if human > 0:` branch deleted in assess; failed at
    `assert offer.offered and offer.recommendation == "SKIP"` (got RUN)."""
    s = _s(pool=["F-1"], human_pending=1)
    offer = deferred.assess(s, [s], [_f(1, "P2")], commit_reachable=True)
    assert offer.offered and offer.recommendation == "SKIP"
    assert "await a human decision" in offer.reasons[0]


def test_any_p2_recommends_run():
    """Red 2026-10-11: mutation `if counts["P2"]:` became `if False:` in assess; failed at
    `assert offer.recommendation == "RUN" and ...` (got SKIP)."""
    s = _s(pool=["F-1"])
    offer = deferred.assess(s, [s], [_f(1, "P2")], commit_reachable=True)
    assert offer.recommendation == "RUN" and offer.counts == {"P1": 0, "P2": 1, "P3": 0}


def test_three_p3_recommend_run_and_two_recommend_skip():
    """Red 2026-10-11: mutation `>= DEFERRED_MIN_P3` became `> DEFERRED_MIN_P3` in assess;
    failed at `assert three.recommendation == "RUN"` (got SKIP)."""
    s3, s2 = _s(pool=["F-1", "F-2", "F-3"]), _s(pool=["F-1", "F-2"])
    three = deferred.assess(s3, [s3], [_f(1), _f(2), _f(3)], commit_reachable=True)
    two = deferred.assess(s2, [s2], [_f(1), _f(2)], commit_reachable=True)
    assert three.recommendation == "RUN"
    assert two.recommendation == "SKIP" and "four agent passes" in two.reasons[0]


def test_an_unreachable_commit_is_reported():
    """Red 2026-10-11: mutation `notes = []` in assess; failed at
    `assert any("not an ancestor of HEAD" in r for r in offer.reasons)`."""
    s = _s()
    offer = deferred.assess(s, [s], [_f(1)], commit_reachable=False)
    assert offer.commit_reachable is False
    assert any("not an ancestor of HEAD" in r for r in offer.reasons)


def test_the_offer_carries_the_runs_audited_tree_and_diff_base():
    """fp-check needs the parent's `base_tree` (STALE) and `base_commit` (scope); the offer hands
    them over as the summary states them, and None for a value that is not a string.

    Red 2026-10-11, two mutations in assess: `base_tree=...` became `base_tree=None`; failed at
    `assert offer.base_tree == "t1"` (None). `base_commit=...` became `base_commit=None`;
    failed at `assert offer.base_commit == "b"` (None).
    """
    s = _s(base_tree="t1")
    offer = deferred.assess(s, [s], [_f(1)], commit_reachable=True)
    assert offer.base_tree == "t1" and offer.to_json()["base_tree"] == "t1"
    assert offer.base_commit == "b"
    bad = _s(base_tree=["t1"], base_commit=7)
    offer = deferred.assess(bad, [bad], [_f(1)], commit_reachable=True)
    assert offer.base_tree is None and offer.base_commit is None


def test_an_older_unconsumed_pool_is_listed_beside_the_newest():
    """Red 2026-10-11: mutation `others = []` in assess; failed at
    `assert offer.other_pools == ["old"]` ([] == ['old'])."""
    old, new = _s("old"), _s("new", pool=[], completed_utc="2026-10-11T11:00:00Z")
    offer = deferred.assess(new, [old, new], [], commit_reachable=True)
    assert offer.other_pools == ["old"]


def test_the_pool_is_l2_5_deferred_then_l3_deferred_each_once():
    """Red 2026-10-11, two mutations in pool_ids: the l25 half deleted failed at
    `assert deferred.pool_ids(l25, l3) == ["F-3", "F-2"]` (got ['F-2', 'F-3']); `return
    list(dict.fromkeys(ids))` became `return ids`, which failed at the same assert (got
    ['F-3', 'F-2', 'F-3'])."""
    l25 = [{"id": "F-3", "verdict": "DEFERRED"}, {"id": "F-1", "verdict": "CONFIRMED"}]
    l3 = {"to_fix": ["F-1"], "deferred": ["F-2", "F-3"]}
    assert deferred.pool_ids(l25, l3) == ["F-3", "F-2"]
    assert deferred.pool_ids(l25, None) == ["F-3"]


def test_findings_for_returns_the_pool_objects_in_pool_order(tmp_path):
    """Red 2026-10-11: mutation `for i in summary["pool"]` became `for i in
    sorted(summary["pool"])` in findings_for; failed at the id-order assert (['F-1', 'F-3']
    against ['F-3', 'F-1'])."""
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "L2.json").write_text(json.dumps([_f(1), _f(2), _f(3)]), encoding="utf-8")
    assert [f["id"] for f in deferred.findings_for(tmp_path, _s(pool=["F-3", "F-1"]))] == \
        ["F-3", "F-1"]


def test_findings_for_loads_an_l2_file_that_starts_with_a_bom(tmp_path):
    """`record` accepts a BOM-prefixed L2 file (it parses bytes) and stores it verbatim, so a
    pool built from it must load.

    Red 2026-10-11: mutation `json.loads(path.read_bytes())` became
    `json.loads(path.read_text(encoding="utf-8"))` in findings_for; failed at the findings_for
    call (LookupError: no readable L2 findings, json refusing the BOM in text).
    """
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "L2.json").write_bytes(b"\xef\xbb\xbf" + json.dumps([_f(1), _f(2)]).encode("utf-8"))
    found = deferred.findings_for(tmp_path, _s(pool=["F-2"]))
    assert [f["id"] for f in found] == ["F-2"]


def test_findings_for_reads_the_file_a_closed_run_stored(git_repo):
    """The path findings_for reads is the one `record` stores and `close` summarises.

    Red 2026-10-11: mutation `"L2.json"` became `"L2.out.json"` in findings_for; failed at
    the findings_for call (LookupError: no readable L2 findings at .../L2.out.json).
    """
    closed_parent(git_repo, p3=2)
    summaries, unreadable = deferred.load_summaries(git_repo)
    assert unreadable == [] and [s["run_id"] for s in summaries] == ["parent"]
    found = deferred.findings_for(git_repo, summaries[0])
    assert summaries[0]["pool"] == ["F-2", "F-3"]
    assert [f["id"] for f in found] == summaries[0]["pool"]
    assert all(f["priority"] == "P3" for f in found)


def test_findings_for_names_a_missing_l2_file(tmp_path):
    """Review Focus 1. Red 2026-10-11: mutation the `except` body replaced by `return []` in
    findings_for; failed at pytest.raises (DID NOT RAISE LookupError)."""
    (tmp_path / ".claude/audits/runs/r1").mkdir(parents=True)
    with pytest.raises(LookupError, match="L2.json"):
        deferred.findings_for(tmp_path, _s())


def test_findings_for_skips_a_row_whose_id_is_not_a_string(tmp_path):
    """A hand-edited L2 row whose id is a list is skipped, not a TypeError: the pool still loads,
    and a pool id that only such a row could have supplied is named as missing.

    Red 2026-10-11: mutation `and isinstance(r.get("id"), str)` removed from the by_id filter
    (and the key read back as `r.get("id")`) in findings_for; failed at the first findings_for
    call with the uncaught `TypeError: cannot use 'list' as a dict key (unhashable type:
    'list')`, which is how this mutation manifests.
    """
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "L2.json").write_text(json.dumps([{"id": ["F-1"], "priority": "P3"}, _f(2)]),
                                 encoding="utf-8")
    assert [f["id"] for f in deferred.findings_for(tmp_path, _s(pool=["F-2"]))] == ["F-2"]
    with pytest.raises(LookupError, match="lacks pool ids F-1"):
        deferred.findings_for(tmp_path, _s(pool=["F-1", "F-2"]))


def test_findings_for_names_pool_ids_the_l2_file_lacks(tmp_path):
    """Red 2026-10-11: mutation the `if missing:` raise deleted in findings_for; failed at
    pytest.raises (the lookup of the absent id died with a bare KeyError, which is a
    LookupError too, so it is the match on the message that fails)."""
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "L2.json").write_text(json.dumps([_f(1)]), encoding="utf-8")
    with pytest.raises(LookupError, match="L2 file lacks pool ids F-9"):
        deferred.findings_for(tmp_path, _s(pool=["F-1", "F-9"]))


def test_an_unreadable_summary_is_reported_not_skipped(tmp_path):
    """Review Focus 2. Red 2026-10-11: mutation `unreadable.append(...)` removed from the
    OSError/ValueError branch of load_summaries; failed at `assert len(unreadable) == 1`
    (0 == 1)."""
    good = tmp_path / ".claude/audits/runs/a"
    bad = tmp_path / ".claude/audits/runs/b"
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    (good / "summary.json").write_text(json.dumps(_s("a")), encoding="utf-8")
    (bad / "summary.json").write_text("{torn", encoding="utf-8")
    summaries, unreadable = deferred.load_summaries(tmp_path)
    assert [s["run_id"] for s in summaries] == ["a"]
    assert len(unreadable) == 1 and unreadable[0].endswith("b/summary.json")


def test_a_summary_naming_another_run_or_another_schema_is_unreadable(tmp_path):
    """findings_for builds a path from the summary's run id, so a summary is trusted only when
    its run id is its directory's name and its schema is the one this code writes.

    Red 2026-10-11, two mutations in load_summaries: `raw["run_id"] != path.parent.name`
    removed, which loaded the "liar" summary; `raw.get("schema") != SUMMARY_SCHEMA` removed,
    which loaded "future" and "bare". Each failed at the `["a"]` assert.
    """
    runs = tmp_path / ".claude/audits/runs"
    bare = _s("bare")
    del bare["schema"]
    for name, body in (("a", _s("a")), ("liar", _s("victim")),
                       ("future", _s("future", schema=2)), ("bare", bare)):
        (runs / name).mkdir(parents=True)
        (runs / name / "summary.json").write_text(json.dumps(body), encoding="utf-8")
    summaries, unreadable = deferred.load_summaries(tmp_path)
    assert [s["run_id"] for s in summaries] == ["a"]
    assert sorted(p.split("/")[-2] for p in unreadable) == ["bare", "future", "liar"]


@pytest.mark.parametrize("over", [
    {"pool": ["F-1", 2]}, {"pool": [["F-1"]]}, {"pool": [None]},
    {"human_pending": True}, {"human_pending": "1"}, {"human_pending": 1.5},
    {"human_pending": None}, {"human_pending": [1]},
], ids=["pool-int", "pool-list", "pool-null", "hp-bool", "hp-str", "hp-float", "hp-null",
        "hp-list"])
def test_a_summary_with_a_malformed_pool_or_human_pending_is_unreadable(tmp_path, over):
    """The rules over a summary raise TypeError on a pool element that is not a string (an
    unhashable one, or a `join` over a number) or a `human_pending` that is not an int, and
    `True` is not an int here, so such a summary is reported unreadable instead.

    Red 2026-10-11 (fix round 1), three mutations in load_summaries. The pool element test
    `not all(isinstance(i, str) for i in raw["pool"])` deleted: the three pool-* cases failed at
    `assert [s["run_id"] for s in summaries] == ["a"]` (['a', 'bad']). The `human_pending` test
    deleted: the five hp-* cases failed at the same assert. `type(raw.get("human_pending")) is
    not int` became `not isinstance(raw.get("human_pending"), int)`: only hp-bool failed, at
    the same assert.
    """
    runs = tmp_path / ".claude/audits/runs"
    for name, body in (("a", _s("a")), ("bad", _s("bad", **over))):
        (runs / name).mkdir(parents=True)
        (runs / name / "summary.json").write_text(json.dumps(body), encoding="utf-8")
    summaries, unreadable = deferred.load_summaries(tmp_path)
    assert [s["run_id"] for s in summaries] == ["a"]
    assert unreadable == [(runs / "bad" / "summary.json").as_posix()]


@pytest.mark.parametrize("prior", [
    ["F-1"], {"F-1": "tried"}, {"F-1": [1]}, {"F-2": [{"gate": "L6"}]},
], ids=["not-a-dict", "not-a-list", "not-rows", "not-in-pool"])
def test_a_summary_with_malformed_prior_attempts_is_unreadable(tmp_path, prior):
    """`findings_for` hands `prior_attempts` to the deferred pass as each finding's brief, so
    a summary whose attempts are not rows of a pool finding is reported unreadable.

    Red 2026-12-09: against f506a1e; all four cases failed at
    `assert [s["run_id"] for s in summaries] == ["a"]` (['a', 'bad']).
    """
    runs = tmp_path / ".claude/audits/runs"
    for name, body in (("a", _s("a")), ("bad", _s("bad", prior_attempts=prior))):
        (runs / name).mkdir(parents=True)
        (runs / name / "summary.json").write_text(json.dumps(body), encoding="utf-8")
    summaries, unreadable = deferred.load_summaries(tmp_path)
    assert [s["run_id"] for s in summaries] == ["a"]
    assert unreadable == [(runs / "bad" / "summary.json").as_posix()]


@pytest.mark.parametrize("declared", [["F-1"], {"F-1": 1}], ids=["not-a-dict", "not-a-string"])
def test_a_summary_with_malformed_declared_parked_is_unreadable(tmp_path, declared):
    """`findings_for` indexes `declared_parked` for each pool finding, so a list would end in a
    TypeError instead of naming the file. A summary whose value is not a map to strings is
    reported unreadable, and one with a well formed map still loads.

    Red 2026-12-30: with `_declared_fit` taken out of `load_summaries` both cases failed at the
    first assertion (['a', 'bad'] == ['a']); without its check of the values, only not-a-string
    did.
    """
    runs = tmp_path / ".claude/audits/runs"
    for name, body in (("a", _s("a", declared_parked={"F-1": "needs a human decision"})),
                       ("bad", _s("bad", declared_parked=declared))):
        (runs / name).mkdir(parents=True)
        (runs / name / "summary.json").write_text(json.dumps(body), encoding="utf-8")
    summaries, unreadable = deferred.load_summaries(tmp_path)
    assert [s["run_id"] for s in summaries] == ["a"]
    assert unreadable == [(runs / "bad" / "summary.json").as_posix()]


def test_a_bom_prefixed_ledger_still_counts_its_parked_rows(tmp_path):
    """A ledger Windows PowerShell 5.1 created starts with a BOM; its first row still counts.

    Red 2026-10-11: mutation `read_text(encoding="utf-8-sig")` became
    `read_text(encoding="utf-8")` in parked_count; failed at
    `assert deferred.parked_count(tmp_path, "r1") == 2` (1 == 2). Each of the three row filters
    (`"verdict" not in row`, the run id, the result) was also removed in turn; each failed at
    the same assert (3 == 2).
    """
    ledger = tmp_path / ".claude/audits/AUDITOR_SCORECARD.jsonl"
    ledger.parent.mkdir(parents=True)
    rows = [{"run_id": "r1", "fix_id": "FIX-0", "result": "parked"},
            {"run_id": "r1", "fix_id": "FIX-1", "result": "parked"},
            {"run_id": "r2", "fix_id": "FIX-0", "result": "parked"},
            {"run_id": "r1", "fix_id": "FIX-2", "result": "fixed"},
            {"run_id": "r1", "auditor": "a", "verdict": "CONFIRMED", "result": "parked"}]
    body = "\n".join(json.dumps(r) for r in rows) + "\n"
    ledger.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    assert deferred.parked_count(tmp_path, "r1") == 2


def test_a_rebuilt_pool_names_each_finding_once_and_pending_never_falls_below_zero(tmp_path):
    """A summary from before `prior_attempts` whose pool already names a parked finding gets it
    once, and a pending count that never counted the parked fix stays at zero.

    Red 2026-12-09, two mutations. `list(dict.fromkeys([*pool, *parked]))` became `[*pool,
    *parked]` in deferred.with_parked; failed at `assert s["pool"] == ["F-1", "F-2"]` (F-1
    twice). `max(0, raw["human_pending"] - fixes_parked)` lost its `max` in
    deferred._with_parked_pool; failed at `assert s["human_pending"] == 0` (-1 == 0).
    """
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps(_s(pool=["F-1", "F-2"])), encoding="utf-8")
    (run / "L4.json").write_text(json.dumps([{"fix_id": "FIX-0", "finding": "F-1"}]),
                                 encoding="utf-8")
    attempts = [{"gate": "L6", "reject_reason": "the fix moves the check past the write"}]
    ledger = tmp_path / ".claude/audits/AUDITOR_SCORECARD.jsonl"
    ledger.write_text(json.dumps({"run_id": "r1", "fix_id": "FIX-0", "result": "parked",
                                  "attempts": attempts}) + "\n", encoding="utf-8")
    [s], _ = deferred.load_summaries(tmp_path)
    assert s["pool"] == ["F-1", "F-2"]
    assert s["prior_attempts"] == {"F-1": attempts}
    assert s["human_pending"] == 0


def test_a_rebuilt_pool_whose_stored_l4_is_unreadable_is_refused_with_the_file(tmp_path):
    """A parked fix's findings are named only by the run's stored L4, so an old summary whose
    L4 cannot be read is refused, naming that file, rather than offered without them.

    Red 2026-12-09: mutation the unreadable L4 refusal in deferred._with_parked_pool replaced by
    `fixes = []`; failed at `assert "L4.json cannot be read" in s[deferred.PARKED_REFUSED]` (the
    reason read "parked fix FIX-0 is not in this run's L4").
    """
    run = tmp_path / ".claude/audits/runs/r1"
    run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps(_s()), encoding="utf-8")
    (run / "L4.json").write_text("{", encoding="utf-8")
    ledger = tmp_path / ".claude/audits/AUDITOR_SCORECARD.jsonl"
    ledger.write_text(json.dumps({"run_id": "r1", "fix_id": "FIX-0", "result": "parked"}) + "\n",
                      encoding="utf-8")
    [s], unreadable = deferred.load_summaries(tmp_path)
    assert unreadable == []
    assert "L4.json cannot be read" in s[deferred.PARKED_REFUSED]
    assert deferred.why_not_offered(s, [s]) == s[deferred.PARKED_REFUSED]
