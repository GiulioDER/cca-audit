"""The prose of the fix audit layer L5.4 must ask for exactly what its code enforces.

Agents follow audit-fix.md (and the Codex SKILL.md, which projects it); the gate and
`fixaudit record` enforce the code. A drift between them either fails every run or hides a step.

Red proof (run 2026-11-22, before the L5.4 prose existed, at abdb25d): `python -m pytest
tests/test_fixaudit_prose.py -q -p no:cacheprovider` gave every test failed on its `assert`
(AssertionError, no collection or fixture error). The production target is audit-fix.md (the
Contract row, Steps 4, 5, 5.4, 5.5, 5.6 and 6, the tier table, D.5), the Codex SKILL.md, and the
agent files cca-fp-check.md, cca-differential-review.md and cca-architect-reviewer.md.
"""

from __future__ import annotations

import contextlib
import io
import pathlib
import re

import pytest

from cca_checks import fixaudit, fixaudit_record, layer_outputs
from cca_checks.plugin.hooks import cca_gate_core as core

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "cca_checks" / "plugin"
PIPELINE = (PLUGIN / "commands" / "audit-fix.md").read_text(encoding="utf-8")
CODEX = (PLUGIN / "codex" / "cca-audit" / "SKILL.md").read_text(encoding="utf-8")
FP_CHECK = (PLUGIN / "agents" / "cca-fp-check.md").read_text(encoding="utf-8")
DIFF_REVIEW = (PLUGIN / "agents" / "cca-differential-review.md").read_text(encoding="utf-8")
ARCHITECT = (PLUGIN / "agents" / "cca-architect-reviewer.md").read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    i = text.find(start)
    assert i >= 0, f"no {start!r}"
    j = text.find(end, i + len(start))
    return text[i:j if j >= 0 else len(text)]


def _flat(text: str) -> str:
    return " ".join(text.split())


STEP_54 = "## Step 5.4"


def _step_54() -> str:
    return _section(PIPELINE, STEP_54, "## Step 5.5")


@pytest.mark.parametrize("name,text", [("audit-fix.md", PIPELINE), ("SKILL.md", CODEX)],
                         ids=["audit-fix.md", "SKILL.md"])
def test_both_clients_name_step_54_and_its_record_command(name, text):
    """Invariant: both clients tell the agent to run Step 5.4 and record it with its tool.
    Failure caught: a client that never mentions L5.4 reaches L5.5, whose record the gate then
    refuses (L5.5 needs L5.4), or Codex reports a run its status check refuses."""
    assert "Step 5.4" in text, name
    assert "fixaudit check" in text, name
    assert "fixaudit record" in text, name


def test_the_heading_the_gate_names_exists():
    """`record` and `resume` send the agent to `core.HEADINGS["L5.4"]` of audit-fix.md, so that
    heading must open a section, between Step 5 and Step 5.5."""
    assert core.HEADINGS["L5.4"] == "Step 5.4"
    assert re.search(r"^## Step 5\.4: ", PIPELINE, re.M)
    assert 0 <= PIPELINE.find("## Step 5: ") < PIPELINE.find(STEP_54) < PIPELINE.find("## Step 5.5")


def test_the_contract_table_lists_l54_between_l5_and_l55():
    """The Contract is the run's checklist: L5.4 sits between rows 5 and 5.5 and names the
    tool that records it (the gate refuses a hand recorded L5.4)."""
    contract = _section(PIPELINE, "## The Contract", "## Arguments")
    rows = [ln for ln in contract.splitlines() if ln.startswith("| ")]
    order = [ln.split("|")[1].strip() for ln in rows]
    assert "5.4" in order, order
    assert order.index("5") < order.index("5.4") < order.index("5.5")
    row = rows[order.index("5.4")]
    assert core.TOOL_LAYERS["L5.4"] in row


def test_step_5_ends_with_the_re_read_cue():
    """The point where the tests go green is where runs stop early; Step 5 must send the agent
    to Step 5.4 before anything else."""
    step5 = _flat(_section(PIPELINE, "## Step 5: ", STEP_54))
    assert ("the tests went green; the fix code has not been audited yet: re-read § Step 5.4"
            in step5)
    step4 = _flat(_section(PIPELINE, "## Step 4:", "## Step 5: "))
    assert "§ Step 5.4" in step4


def test_step_4_documents_the_l4_fields_the_fix_audit_reads():
    """`fixaudit check` and `record` read these fields from the stored L4 file; an agent that
    never heard of them is refused with no idea what to write."""
    step4 = _section(PIPELINE, "## Step 4:", "## Step 5: ")
    for field in ("fix_id", "finding", "files", "sibling_patterns", "sibling_reason",
                  "failure_test", "size_reason"):
        assert f"`{field}`" in step4, field
    assert "`re:`" in step4
    assert "record L4 again" in _flat(step4)


def test_step_54_names_the_files_and_paths_the_tool_reads():
    step = _step_54()
    for path in (fixaudit_record.SIBLINGS.as_posix(), fixaudit_record.AUDIT.as_posix(),
                 fixaudit.REPORT, fixaudit_record.JOURNAL):
        assert path in step, path
    assert "--audit .claude/audits/out/L5.4.json" in step
    assert "FA-<k>-<n>" in step
    assert "`resolves`" in step
    assert '"not_applicable"' in step


def test_step_54_lists_every_fix_audit_verdict_and_the_disposition_rules():
    """The verdict file is refused for any verdict outside FA_VERDICTS, and a sibling hit for
    any disposition other than not_applicable with a reason."""
    step = _flat(_step_54())
    for verdict in layer_outputs.FA_VERDICTS:
        assert f"`{verdict}`" in step, verdict
    assert f"at most {fixaudit.MAX_AUDITORS}" in step
    assert f"over {fixaudit.MAX_HITS_PER_PATTERN}" in step
    assert "`too_broad`" in step
    assert "`bug-auditor:DAT`" in step
    assert "`delta_hunks`" in step


def _help(cmd: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        fixaudit_record.main([cmd, "--help"])
    return out.getvalue()


def test_every_fixaudit_flag_the_prose_uses_exists():
    """Each `python -m cca_checks fixaudit <cmd> --flag` in Step 5.4 is a real option of that
    subcommand, and the journal command names every required one."""
    step = _step_54().replace("\\\n", " ")  # a shell line continuation joins its two lines
    commands = re.findall(r"python -m cca_checks fixaudit (check|journal|record)([^\n`]*)", step)
    assert {c for c, _ in commands} == {"check", "journal", "record"}
    for cmd, rest in commands:
        known = _help(cmd)
        for flag in re.findall(r"(--[a-z-]+)", rest):
            assert flag in known, (cmd, flag)
    journal = next(rest for cmd, rest in commands if cmd == "journal")
    for flag in ("--finding", "--fix-id", "--pass", "--verdict", "--reason"):
        assert flag in journal, flag
    assert "--verdict PARKED" in step
    assert f"{fixaudit_record.CAP}" in step


def test_red_proof_of_a_fix_audit_fix_uses_its_pass_snapshot():
    """A fix audit repair is proved against the tree its pass audited, never the L4 snapshot,
    where the bug did not exist and every honest test reads TAUTOLOGICAL."""
    snap = ".claude/audits/.fixaudit_snapshot/pass-<k>"
    step = _flat(_step_54())
    assert f"tautology snapshot --snapdir {snap}" in step
    step56 = _flat(_section(PIPELINE, "## Step 5.6", "## Step 6"))
    assert f"--proof FA-<k>-<n>=<nodeid>@{snap}" in step56


def test_fast_runs_the_checks_only():
    tiers = _section(PIPELINE, "**What each tier runs:**", "**No finding is ever edited")
    row = next((ln for ln in tiers.splitlines() if ln.startswith("| L5.4")), "")
    cells = [c.strip() for c in row.split("|")[1:-1]]
    assert len(cells) == 4, row
    assert "fixaudit check" in cells[1] and "--audit" not in cells[1]
    assert "auditor" in cells[2] and "auditor" in cells[3]


def test_regression_diff_and_architect_take_the_sibling_list_as_in_scope():
    """A sibling edit is part of its fix: L5.5 must not call it SCOPE_CREEP, nor L6 a phantom fix."""
    for name, text in (
        ("Step 5.5", _section(PIPELINE, "## Step 5.5", "## Step 5.6")),
        ("Step 6", _section(PIPELINE, "## Step 6", "## Step 7")),
        ("differential-review", DIFF_REVIEW),
        ("architect-reviewer", ARCHITECT),
    ):
        flat = _flat(text)
        assert "sibling" in flat, name
        assert "in scope" in flat, name
    assert "not SCOPE_CREEP" in _flat(DIFF_REVIEW)
    assert "not a phantom fix" in _flat(ARCHITECT)
    assert "`size_reason`" in DIFF_REVIEW


def test_the_deferred_pass_owes_l54():
    second = _section(PIPELINE, "## Second Pass", "**D.6 Step 5.6")
    d5 = _flat(second[second.find("**D.5 Steps"):])
    assert "Step 5.4" in d5


def test_fp_check_documents_the_resolved_verdict():
    """fp-check is the verifier of the fix audit pass; it must know MODE=FIXAUDIT, emit
    RESOLVED with the id it resolves, and OUT_OF_SCOPE for findings outside the fix hunks."""
    status = _section(FP_CHECK, "## Status Block", "## Input")
    assert "FIXAUDIT" in status
    assert "MODE=FIXAUDIT" in _section(FP_CHECK, "## Input", "## Verdict per Finding")
    verdicts = _section(FP_CHECK, "Emit exactly one verdict", "## Deterministic-first")
    assert "**RESOLVED** *(MODE=FIXAUDIT only)*" in verdicts
    assert "**OUT_OF_SCOPE** *(MODE=FIXAUDIT only)*" in verdicts
    assert "`resolves`" in verdicts
    description = next(ln for ln in FP_CHECK.splitlines() if ln.startswith("description:"))
    assert "RESOLVED" in description
    output_format = _section(FP_CHECK, "## Output Format", "## Execution Logging")
    assert re.search(r"^\| FA-\d+-\d+ \| RESOLVED \| ", output_format, re.M)
    rule = FP_CHECK[FP_CHECK.find("**Artifact-or-UNCERTAIN rule:**"):].split("\n\n")[0]
    assert "`RESOLVED`" in rule


def test_codex_writes_the_l54_files_and_queues_the_auditors():
    """Codex omits the optional trail, but `fixaudit record` reads the sibling dispositions and
    the verdict file, so the adapter must say they are written; and its auditors go through the
    six slot queue like any other dispatch."""
    flat = _flat(CODEX)
    assert ".claude/audits/out/L5.4-siblings.json" in flat
    assert ".claude/audits/out/L5.4.json" in flat
    assert "MODE=FIXAUDIT" in flat
    apply = _flat(_section(CODEX, "## Apply fixes safely", "## Gate before reporting"))
    assert "Step 5.4" in apply and "six slot queue" in apply


# Fix round 1 (2026-11-22). Red: each test below failed on its `assert` against 865fc61's prose.


def test_a_fix_audit_repair_never_retakes_the_step_4_snapshot():
    """`tautology snapshot` rmtrees its directory, so a repair that re-takes Step 4's default
    snapshot replaces the pre-L4 content with fixed content, and every original P1 proof judged
    against it then reads TAUTOLOGICAL at L5.6."""
    step4 = _flat(_section(PIPELINE, "## Step 4:", "## Step 5: "))
    assert "once per run, before the first L4 edit" in step4
    loop = _flat(_step_54())
    loop = loop[loop.find("3. Go back to § Step 4"):loop.find("**Scope and backlog.**")]
    assert "never re-take its snapshot" in loop
    assert "pass snapshot of step 2 replaces it" in loop


def test_every_verdict_row_carries_every_field():
    """`l54_audit` requires priority, file, line, claim, fix_id and finding on every row, a
    RESOLVED or OUT_OF_SCOPE one included; a verifier told otherwise writes a refused file."""
    step = _flat(_step_54())
    assert "every row, `RESOLVED` and `OUT_OF_SCOPE` included, carries every field" in step
    resolved = _flat(FP_CHECK[FP_CHECK.find("- **RESOLVED** *(MODE=FIXAUDIT only)*"):
                              FP_CHECK.find("- **OUT_OF_SCOPE** *(MODE=FIXAUDIT only)*")])
    for field in ("priority", "file", "line", "claim"):
        assert f"`{field}`" in resolved, field


def test_codex_adapter_row_runs_fixaudit_from_the_package():
    adapter = _section(CODEX, "## Apply the Codex adapter", "\n## Guard")
    row = next(ln for ln in adapter.splitlines() if "cca_checks tautology" in ln)
    assert "python -m cca_checks fixaudit" in row and "L5.4" in row


def test_the_shared_file_park_rule_names_its_way_out():
    cap = _flat(_step_54())
    cap = cap[cap.find("**The cap.**"):cap.find("**Red proof.**")]
    assert "no hunk left" in cap
    assert "or the next pass re-verifies the open fix audit findings `RESOLVED`" in cap


def test_an_empty_auditor_list_still_gets_an_auditor_and_a_verdict_file():
    step = _flat(_step_54())
    assert "When `auditors` is empty" in step and "`bug-auditor` runs" in step
    assert '`"findings": []`' in step


def test_fast_cue_follows_its_record_and_a_new_failure_test_reruns_step_5():
    step = _step_54()
    fast = step[step.find("**On FAST that is the whole layer.**"):step.find("**Part 2")]
    assert "§ Step 6" in fast
    assert "then Step 5 again" in _flat(step[step.find("2. **New mechanism flags**"):
                                            step.find("3. **Size**")])


def test_the_fix_attempt_budget_line_has_no_dash_punctuation():
    budget = _section(PIPELINE, "## Fix Attempt Budget", "- `attempts[FIX-id]`")
    assert "—" not in budget


# Task 10 (2026-11-22). Red: each test below failed on its `assert` against 6fae059's prose, which
# snapshotted "every file you will edit" and said nothing of siblings (targets: audit-fix.md Step 4
# and Step 5.4 loop step 2, the Codex SKILL.md "Apply fixes safely").

SIBLINGS_DIR = ".claude/audits/.fixaudit_snapshot/siblings"


def test_step_4_snapshot_is_production_files_only_and_says_why():
    """Failure caught: a snapshotted new test is deleted by `tautology verify`, INCONCLUSIVE."""
    step4 = _flat(_section(PIPELINE, "## Step 4:", "## Step 5: "))
    assert "every production file a fix changes" in step4
    assert "Never snapshot a test file you add or edit" in step4
    assert "or deletes it when it is new" in step4
    assert "every file you will edit" not in step4


def test_pass_snapshot_is_production_files_only():
    loop = _flat(_step_54())
    assert "every production file the repairs of this pass will change" in loop
    assert "never a test file" in loop


@pytest.mark.parametrize("text", [PIPELINE, CODEX], ids=["audit-fix.md", "SKILL.md"])
def test_siblings_get_their_own_snapshot_before_their_first_edit(text):
    """Failure caught: a sibling edited after the Step 4 snapshot is judged already fixed."""
    flat = _flat(text)
    assert f"tautology snapshot --snapdir {SIBLINGS_DIR} <files>" in flat
    assert f"--proof <FINDING>=<nodeid>@{SIBLINGS_DIR}" in flat
    assert "siblings-2" in flat
    assert "since a snapshot replaces its directory" in flat


@pytest.mark.parametrize("text", [PIPELINE, CODEX], ids=["audit-fix.md", "SKILL.md"])
def test_both_clients_keep_test_files_out_of_snapshots(text):
    flat = _flat(text)
    assert "never a test file" in flat.lower() or "never snapshot a test file" in flat.lower()


def test_configuration_lists_the_siblings_snapshot_dir():
    cfg = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    assert ".fixaudit_snapshot/siblings/" in cfg


# Run 20261122T184346Z, L4 (2026-11-22). Red: each test below failed on its `assert` against the
# prose at 023a1b5, except where its docstring names another baseline (targets: audit-fix.md
# Steps 5.4, 5.5 and 6, the Codex SKILL.md, and docs/configuration.md).

def _sibling_sweep() -> str:
    step = _step_54()
    return _flat(step[step.find("1. **Sibling sweep**"):step.find("2. **New mechanism flags**")])


def test_the_dispositions_file_is_bound_to_the_run_in_every_place_it_is_shown():
    """FIX-001, FIX-002 (ENV-001, STAKES-003): `fixaudit record` refuses a dispositions file
    without the open run's `run_id`; prose showing the old flat map writes a refused file."""
    sweep = _sibling_sweep()
    assert '{"run_id": "<the run_id pipeline start printed>",' in sweep
    assert '"hits": {"S-1a2b3c4d5e": {"disposition": "not_applicable"' in sweep
    assert "`fixaudit record` refuses a file without it, or with another run's" in sweep
    assert "carrying this run's `run_id`" in _flat(CODEX)
    cfg = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    row = next(ln for ln in cfg.splitlines() if ln.startswith("| `out/L5.4-siblings.json`"))
    assert "`run_id`" in row and "`hits`" in row and "`skipped`" in row


def test_skipped_files_need_a_reason_in_both_clients():
    """FIX-003 (SEC-001): `fixaudit check` prints `skipped`, and `record` refuses while a skipped
    non-test path has no reason under "skipped"."""
    step = _flat(_step_54())
    assert "`skipped`, `auditors`, `delta_hunks`" in step
    assert '"skipped": {"assets/logo.png": "<why this edit needs no audit>"}' in step
    assert "**Skipped edits** (`skipped`)" in step
    assert "`record` refuses while one has none" in step
    assert "a reason for each skipped file that is not a test" in _flat(CODEX)


def test_a_refusal_or_an_oversized_fix_reruns_step_5_before_the_check():
    """FIX-007 (DOC-001): recording L4 again makes L5 older than L4, so Step 5 runs again before
    `fixaudit check`; the old sentence skipped it."""
    step = _flat(_step_54())
    assert "Fix L4.json, record L4 again, and run `fixaudit check` again" not in step
    assert ("Fix L4.json, record L4 again, then Step 5 again, then run `fixaudit check` again"
            in step)
    size = step[step.find("3. **Size**"):step.find("**On FAST")]
    assert ("names `size_reason` in L4: record L4 again with it, then Step 5 again, then "
            "`fixaudit check` again") in size


def test_the_cap_names_both_counts():
    """FIX-009 (STAKES-001): the cap counts kept passes as well as journal rows."""
    cap = _flat(_step_54())
    cap = cap[cap.find("**The cap.**"):cap.find("**Red proof.**")]
    assert "and takes the larger" in cap


def test_every_l54_handoff_passes_the_skipped_reasons():
    """FA-1-1 (FIX-003, SEC-001): the "Skipped edits" paragraph says the auditors and L6 read the
    skipped reasons, so every handoff that feeds them carries the `skipped` paths with their
    reasons: the Part 2 auditor scope, the fp-check FIXAUDIT prompt, Step 5.5 and (inherited)
    Step 6. The prose also says what is dropped: a binary file has no hunks, and a file that is
    not UTF-8 loses only its hunks holding U+FFFD.

    Node: tests/test_fixaudit_prose.py::test_every_l54_handoff_passes_the_skipped_reasons.
    Red 2026-11-22 on the pass-1 tree (run 20261122T184346Z, before the repair): failed at the
    `assert reasons in scope` (the auditor scope listed no skipped reasons).
    """
    step = _flat(_step_54())
    reasons = 'the paths under `skipped`, each with its reason from the "skipped" map'
    scope = step[step.find("Your scope, and nothing else:"):step.find("Report bugs in")]
    assert reasons in scope
    fp = step[step.find("MODE=FIXAUDIT, pass <k>"):step.find("For each finding, verify")]
    assert "and the skipped paths with their reasons" in fp
    handoff = _flat(_section(PIPELINE, "## Step 5.5", "subagent_type: differential-review"))
    assert 'the `skipped` paths with their reasons (the "skipped" map of' in handoff
    step6 = _flat(_section(PIPELINE, "## Step 6", "subagent_type: architect-reviewer"))
    assert "the skipped paths with their reasons" in step6
    skipped = step[step.find("**Skipped edits**"):step.find("**On FAST")]
    assert "no hunk of theirs reaches `delta_hunks`" not in skipped
    assert "A binary file has no hunks" in skipped
    assert "its other hunks still reach `delta_hunks`" in skipped
    codex = _flat(CODEX)
    assert "other hunks still reach `delta_hunks`" in codex
    assert "hand the skipped paths with their reasons" in codex


def test_step_4_gives_each_fix_its_own_agent():
    """Invariant: Step 4 dispatches one fixer agent per fix, those with disjoint files in one
    message. Failure mode (marimo deferred run, 2026-12-09): Step 4 named no dispatch, so one
    agent took every SQL fix and every other fix waited on it.
    Red 2026-12-10: against audit-fix.md at 3577bb4; failed
    `assert '**One fixer agent per fix.**' in ...`."""
    step = _flat(_section(PIPELINE, "## Step 4", "## Step 5"))
    assert "**One fixer agent per fix.**" in step
    assert "files do not overlap in ONE message" in step
    assert "each still get their own agent, run one after another" in step


def test_the_cap_prose_states_the_carried_cap_the_code_uses():
    """Invariant: the prose's budget for a finding that was parked before is the code's
    CARRIED_CAP. Red 2026-12-25: against audit-fix.md at 9e48b8b, which gave it to a deferred run
    only; failed `assert 'gets **1** more cycle, not a fresh' in ...`."""
    budget = _flat(_section(PIPELINE, "## Fix Attempt Budget", "## Step 4"))
    assert f"gets **{fixaudit_record.CARRIED_CAP}** more cycle, not a fresh" in budget


def test_the_sibling_sweep_stops_at_one_hop_in_every_reader():
    """Invariant: the agents are told what `sibling_hits` and `fixaudit record` enforce: a
    sibling fix starts no sweep, its sites (`siblings.beyond`, hop 2) go to the backlog unedited,
    and fp-check scopes a finding by `siblings.hits` only. Failure mode (marimo run, 2026-12-11):
    a fixer chased the sites a sibling fix's line showed, and each fix fed the next sweep.
    Red 2026-12-11: against audit-fix.md, SKILL.md and cca-fp-check.md at da658ca; failed
    `assert '**The sweep stops at one hop.**' in ...`."""
    step = _flat(_step_54())
    assert "**The sweep stops at one hop.**" in step
    assert "A sibling fix starts no sweep of its own." in step
    assert "`siblings.beyond` (`\"hop\": 2`" in step
    assert "a reason naming its hop" in step
    assert "refuses while the fixes edit a hop 2 site" in step
    assert "every hop 2 sibling site (`siblings.beyond`" in step
    assert "<S id> hop 2 <file:line> <reason>" in PIPELINE
    assert "a sibling fix starts no sweep of its own" in _flat(CODEX)
    assert "A hop 2 site under `siblings.beyond` is not one." in _flat(FP_CHECK)
