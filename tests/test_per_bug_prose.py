"""The prompts must run the fix queue as the package enforces it: one bug, one commit, one landing.

Red 2026-12-25: run against the prompts of 9e48b8b, 20 of the 29 cases failed, each on its `assert`.
The other 9 are the argument words that were documented already; they are controls.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import pytest

from cca_checks.plugin.hooks import cca_gate_core as core

PLUGIN = pathlib.Path(__file__).resolve().parents[1] / "cca_checks" / "plugin"
PIPELINE = (PLUGIN / "commands" / "audit-fix.md").read_text(encoding="utf-8")
CODEX = (PLUGIN / "codex" / "cca-audit" / "SKILL.md").read_text(encoding="utf-8")
OPENCODE = (PLUGIN / "opencode" / "commands" / "audit-fix.md").read_text(encoding="utf-8")
ARCHITECT = (PLUGIN / "agents" / "cca-architect-reviewer.md").read_text(encoding="utf-8")


def _section(heading: str, text: str = PIPELINE) -> str:
    """The section under `heading`, joined to one line; empty when there is none."""
    found = re.search(rf"^{re.escape(heading)}.*?(?=^## |\Z)", text, re.M | re.S)
    return " ".join(found.group(0).split()) if found else ""


def _in_order(text: str, *parts: str) -> list[str]:
    """The parts of `parts` that `text` lacks after the one before."""
    at, missing = 0, []
    for part in parts:
        found = text.find(part, at)
        if found < 0:
            missing.append(part)
        else:
            at = found + len(part)
    return missing


def test_the_contract_lists_the_fix_run_and_how_it_lands():
    rows = [r for r in _section("## The Contract").split(" | ") if "`" in r]
    for command in ("pipeline start --mode FIX --from", "pipeline queue check",
                    "pipeline queue opened"):
        assert any(command in row for row in rows), command


@pytest.mark.parametrize("word", sorted(core.AUDIT_KEYWORDS))
def test_every_argument_word_is_documented(word):
    assert f"- `{word}" in _section("## Arguments")


@pytest.mark.parametrize("flag", ["--queue", "--test-cmd"])
def test_the_contract_records_the_new_flags(flag):
    assert flag in _section("## The Contract")


def test_step_3_queues_p1_and_p2():
    step = _section("## Step 3:")
    assert "--queue <N>" in step
    assert '"to_fix": [], "queue": [<ids>], "deferred": [<ids>]' in step


def test_the_loop_is_in_order():
    loop = _section("## The fix queue")
    assert not _in_order(
        loop, "pipeline start --mode FIX --from <audit run> --finding <id>", "Steps 4 to 6",
        "git commit", "pipeline close", "pipeline queue check <id>", "git push", "gh pr create",
        "pipeline queue opened <id>", "next finding", "git switch <start_branch>")


def test_a_second_try_is_briefed_with_the_first():
    loop = _section("## The fix queue")
    assert "`git show <first commit>`" in loop
    assert "its `attempts`" in loop


def test_a_fix_does_not_append_its_test_where_the_next_one_will():
    """Two branches that each append to one file always conflict, so the second fix would wait.
    Red 2026-12-25: failed at its assertion against the section as of 98df755."""
    assert "never at the end of the file" in _section("## The fix queue")


def test_continue_passes_no_pr_on():
    """`refresh` is the one step every `continue` runs, a waiting fix alone included.
    Red 2026-12-25: failed at its assertion against the section as of 19304cd.
    """
    assert "pipeline queue refresh --no-pr" in _section("## The fix queue")


def test_the_user_hears_that_their_commits_are_pushed_with_the_fixes():
    """A fix on the user's own branch cannot be pushed without the commits below it.
    Red 2026-12-25: failed at its assertion against the section as of 19304cd.
    """
    assert "every commit below it" in _section("## The fix queue")


def test_uncommitted_work_is_committed_only_after_one_question():
    loop = _section("## The fix queue")
    assert "Commit them first" in loop
    assert loop.find("Commit them first") < loop.find("pipeline start --mode FIX --from")
    assert "Without a yes" in loop


def test_nothing_is_published_but_what_queue_check_printed():
    loop = _section("## The fix queue")
    assert "Never force a push" in loop
    assert "never merge" in loop


def test_a_refused_push_is_put_on_hold():
    """Without it `next` names the same fix for ever.
    Red 2026-12-25 against 11bac49: `pipeline queue hold <id>` was missing.
    """
    loop = _section("## The fix queue")
    assert not _in_order(loop, "A refused push", "pipeline queue hold <id>", "Then the next finding")


def test_a_sibling_that_is_queued_is_left_to_its_own_run():
    step = _section("## Step 5.4:")
    assert "itself a queued finding" in step
    assert "`not_applicable`" in step[step.find("itself a queued finding"):][:300]


def test_blocked_and_parked_end_one_finding():
    step = _section("## Step 6:")
    assert "pipeline end-fix --as blocked" in step
    assert "pipeline end-fix --as parked" in step
    assert "pipeline end-fix --as dropped" in _section("## The fix queue")


def test_the_architect_judges_one_finding_in_a_fix_run():
    assert "A FIX run holds one finding" in " ".join(ARCHITECT.split())


def test_the_deferred_pass_queues_its_p1_and_p2_too():
    second = _section("## Second Pass:")
    assert "Its P1 and P2 findings go to `queue`" in second
    assert "every CONFIRMED finding is planned; UNCERTAIN" not in second


@pytest.mark.parametrize("text", [CODEX, OPENCODE], ids=["codex", "opencode"])
def test_the_other_clients_name_the_loop_and_continue(text):
    flat = " ".join(text.split())
    assert "§ The fix queue" in flat
    assert "`continue`" in flat


def test_codex_may_publish_what_the_queue_prints():
    """The skill used to forbid every push, which would have left each fix unlanded."""
    flat = " ".join(CODEX.split())
    assert "Do not push, open a pull request, merge," not in flat
    assert "only the commands `pipeline queue check` prints" in flat


@pytest.mark.parametrize("text", [PIPELINE, CODEX, OPENCODE], ids=["claude", "codex", "opencode"])
def test_every_queue_command_the_prose_names_exists(text):
    named = set(re.findall(r"pipeline queue ([a-z]+)\b[^`\n]*`", text))
    listed = subprocess.run(
        [sys.executable, "-m", "cca_checks", "pipeline", "queue", "--help"],
        capture_output=True, text=True, check=True).stdout
    known = set(re.search(r"\{([a-z,]+)\}", listed).group(1).split(","))
    assert named and named <= known
