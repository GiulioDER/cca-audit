# Per-Bug Fix Runs Implementation Plan

> This is a record. It is the build plan of a change, true as of its date, and it is not an instruction to a later reader. What is current is in the live documents named in [AGENTS.md](../../../AGENTS.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/audit-fix` audits once, then takes each CONFIRMED P1 and P2 through its own gated run, commit and pull request before the next one starts.

**Architecture:** The audit run records its P1 and P2 findings as a `queue` at L3 and `close` writes `runs/<run_id>/queue.json`. A new run mode, `FIX`, takes one queued finding, carries L1 to L3 over from the audit run, and owes L4 to L6 unchanged. The package decides and records everything in the queue; the orchestrator itself runs `git push` and `gh pr create`, so the client's permission rules still see them.

**Tech Stack:** Python 3 standard library, git 2.38 or later, `gh`, pytest.

**Spec:** [2026-12-25-per-bug-fix-runs-design.md](../specs/2026-12-25-per-bug-fix-runs-design.md)

## Global Constraints

- Every behaviour change has a test shown red first in its intended assertion, by mutation or against the commit before; the docstring records what was seen. An ImportError is not red proof: add the new symbol, then mutate its body.
- `cca_checks/plugin/hooks/*.py` import the standard library only and never `cca_checks`.
- No dash as punctuation; no `TODO`, `FIXME`, `XXX`, `HACK`; a suppression names its code and reason.
- P3 findings are never queued. LITE is exempt from every rule here.
- A run opened by an older version finishes under the old rules: `start` writes `"per_bug": true`, and each new rule applies only to a state that has it.
- Fix branches are named `cca/<audit run>/<finding id>`. Nothing is force-pushed. Nothing is merged into the default branch.
- The package never runs `git push` or `gh pr create`.
- Targeted tests run here; the full suite runs on VPS2 (owner rule). `test_this_tree_passes_the_doc_check` fails there for want of `.git`; run that one here.

## Review Focus

1. A finding id with characters git refuses in a branch name (`SEC 1`, `a..b`): `start` refuses with the id named, and no branch is left behind. Pinned in Task 3.
2. The user edits a file by hand between two fix runs: `start` refuses the dirty tree and touches nothing. Pinned in Task 3.
3. The test merge is interrupted or a test command crashes: the original branch is checked out again, with no merge in progress. Pinned in Task 5.
4. `queue.json` is truncated or hand-edited: `queue`, `start` and `close` refuse naming the file; the Stop hook lets the session end. Pinned in Tasks 1 and 7.
5. The pull request was squash-merged, so the fix commit is not an ancestor of the default branch: `continue` still counts it as merged, from GitHub's answer. Pinned in Task 6.

## File map

| File | Change |
|---|---|
| `cca_checks/fix_queue.py` (new) | the queue file: shape, statuses, transitions, what is next. No git |
| `cca_checks/landing.py` (new) | git and `gh` questions: landing kind, branches, test merge, pull request state |
| `cca_checks/layer_outputs.py`, `cca_checks/pipeline_state.py`, `cca_checks/pipeline_cli.py` | L3 `queue`, FIX mode, close rules, `pipeline queue` |
| `cca_checks/deferred.py`, `cca_checks/fixaudit_record.py`, `cca_checks/plugin/tools/cca_tautology_check.py`, `cca_checks/bugs/pending.py` callers | FIX-aware reads |
| `cca_checks/plugin/hooks/cca_gate_core.py`, `cca_checks/plugin/hooks/cca_stop_guard.py` | FIX layers, `continue` and `no-pr`, queue hold |
| `cca_checks/plugin/commands/audit-fix.md`, the Codex skill, the opencode command | the new flow |
| `tests/test_fix_queue.py`, `tests/test_fix_runs.py`, `tests/test_landing.py`, `tests/test_per_bug_prose.py` (new) | tests |

---

### Task 1: The queue file

**Files:** Create `cca_checks/fix_queue.py`, `tests/test_fix_queue.py`

**Interfaces (produces):**

```python
STATUSES = ("pending", "fixing", "committed", "pr_open", "waiting", "parked", "blocked", "skipped", "dropped")
class QueueError(ValueError): ...
def path(root, run_id: str) -> pathlib.Path            # runs/<run_id>/queue.json
def create(root, run_id: str, findings: list[dict], *, no_pr: bool, owner_session: str | None) -> dict
def load(root, run_id: str) -> dict | None             # None when absent; QueueError when malformed
def all_queues(root) -> list[dict]                     # oldest first; QueueError names a bad file
def unfinished(root) -> dict | None                    # the one with a pending or fixing entry, not stopped
def next_pending(queue: dict) -> dict | None           # the fixing entry, else the first pending one
def move(root, run_id: str, finding: str, status: str, **fields) -> dict   # validates, writes atomically
def stop(root, run_id: str, reason: str) -> dict
def pause(root, run_id: str, reason: str) -> dict
def unpause(root, run_id: str) -> dict
```

The queue object: `{"schema": 1, "run_id", "landing": null|"pr"|"commit", "base": null, "start_branch": null, "local_only": bool|null, "no_pr": bool, "owner_session", "stop_refusals": 0, "stop_logged": false, "paused": null, "stopped": null, "entries": [...]}`. An entry: `{"id", "priority", "status", "fix_run", "branch", "base", "commit", "pr", "waits_for": [], "reason", "attempts": [], "retried": false, "rebuilt": false}`.

Allowed moves:

| from | to |
|---|---|
| `pending` | `fixing`, `skipped` |
| `fixing` | `committed`, `parked`, `blocked`, `dropped`, `skipped` |
| `committed` | `pr_open`, `waiting`, `pending` (rebuild on a new base), `blocked` |
| `waiting` | `pr_open`, `pending`, `blocked`, `skipped` |
| `skipped`, `parked` | `pending` |

- [ ] **Step 1: Write the failing tests**
  - `test_p1_come_first_then_the_given_order`: findings `[("A","P2"),("B","P1"),("C","P2")]` give entry ids `["B","A","C"]`, all `pending`.
  - `test_a_move_the_table_does_not_allow_is_refused`: parametrized `("pending","pr_open")`, `("dropped","pending")`, `("blocked","pending")`; `pytest.raises(QueueError, match="cannot go from")`; the file's bytes are unchanged.
  - `test_a_parked_finding_is_retried_once`: `parked` to `pending` sets `retried` true and keeps `attempts`; after a second `parked`, moving to `pending` raises.
  - `test_a_truncated_queue_file_is_refused_by_name`: file holds `{"schema": 1`; `load` raises with the path in the message.
  - `test_a_stopped_queue_is_not_unfinished`: after `stop`, `unfinished(root) is None` and entries keep their status.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_fix_queue.py`. Expected: every test fails.
- [ ] **Step 3: Implement** the interface. Write with a temporary file and `os.replace`, as `pipeline_state._store_run_file` does.
- [ ] **Step 4: Run again.** Expected: pass. For each test, mutate the line it guards, record the assertion that failed in its docstring, restore.
- [ ] **Step 5: Commit** `Add the per-bug fix queue file`

### Task 2: The audit run ends with a queue

**Files:** Modify `cca_checks/layer_outputs.py` (`l3_plan`), `cca_checks/pipeline_state.py` (`PipelineState`, `start`, `_check_counts`, `_check_shape`, `_write_summary`, `close`), `cca_checks/pipeline_cli.py`, `cca_checks/plugin/hooks/cca_gate_core.py` (`edit_reasons`), `tests/conftest.py`. Test: `tests/test_fix_runs.py`, `tests/test_layer_outputs.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `l3_plan(data, to_fix, deferred, l25, queue=0)` returning a dict that also has `"queue"`; `PipelineState.per_bug: bool`, `PipelineState.no_pr: bool`; `start(..., no_pr=False)`; CLI `pipeline start --no-pr`, `pipeline record L3 --queue <N>`; `conftest.batch_run(repo)`, which sets `per_bug` to false in the open state (a run opened by 0.20.0).

- [ ] **Step 1: Write the failing tests**
  - `test_a_confirmed_p2_in_to_fix_is_refused`: per-bug STANDARD run, `to_fix: ["F-1"]` (P2); `RecordRefused` matching `queue`. The same record passes after `batch_run(repo)`, and on LITE.
  - `test_every_confirmed_finding_is_fixed_queued_or_deferred`: 2 confirmed, `--queue 1`: refused; `--queue 2`: recorded.
  - `test_a_p3_cannot_be_queued`: refused, naming the id.
  - `test_an_audit_run_with_a_queue_owes_l6_and_no_fix_layer`: after L3 with 2 queued, `required_layers` holds `L6` and neither `L4` nor `L5`; close succeeds and `queue.json` lists both as `pending`.
  - `test_queued_findings_are_not_in_the_deferred_pool`: `summary.json` `pool` holds only the P3.
  - `test_a_deferred_run_queues_its_p1_and_p2_and_fixes_its_p3`: pool of 1 P2 and 1 P3; L3 `to_fix` P3, `queue` P2 is accepted, and the queue file has two entries, `P3` with status `committed` and the P2 `pending`.
  - `test_a_new_audit_is_refused_while_a_queue_has_pending_findings`: `start("STANDARD")` raises naming `continue` and `queue stop`; it succeeds once the only entry is `waiting`.
  - `test_the_fixer_may_not_edit_a_run_that_only_queues`: `edit_reasons(..., "fixer", "app.py")` is non-empty when L3 planned 0 fixes and queued 1.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_fix_runs.py tests/test_layer_outputs.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** The sum rule becomes `to_fix + queue + deferred == confirmed`. `close` creates the queue when L3 queued anything, or when a DEFERRED run fixed something (entry id `P3`, priority `P3`, `fix_run` the deferred run itself, `commit` HEAD).
- [ ] **Step 4: Adapt the existing tests.** Tests that drive the batch L4 path in a DIFF or HUNT run call `batch_run(repo)` right after `start`; put the call inside the shared helpers (`closed_parent`, `_through_l3`) where one exists. Change no assertion.
- [ ] **Step 5: Run** the two files above and `tests/test_pipeline_state.py tests/test_deferred.py tests/test_gate_core.py tests/test_pipeline_cli.py`, in parallel processes. Expected: pass. Record red proofs.
- [ ] **Step 6: Commit** `End an audit run with a queue of its P1 and P2 findings`

### Task 3: Start a fix run

**Files:** Modify `cca_checks/pipeline_state.py`, `cca_checks/pipeline_cli.py`, `cca_checks/plugin/hooks/cca_gate_core.py` (`MODES`, `required_layers`, `predecessors`). Create `cca_checks/landing.py`. Test: `tests/test_fix_runs.py`, `tests/test_landing.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `MODES = ("DIFF", "HUNT", "DEFERRED", "FIX")`; `PipelineState.finding: str | None`; `start(tier, "FIX", parent=<audit run>, finding=<id>)`; CLI `pipeline start --mode FIX --from <run> --finding <id>` (`--tier` optional only here: it is the audit run's).
- `landing.py` produces:

```python
class LandingError(ValueError): ...
def is_clean(root) -> bool                         # ignores .claude/audits
def default_ref(root) -> str | None                # origin/HEAD, origin/master, origin/main
def decide(root, run: Runner = gh) -> Landing      # Landing(kind, base, start_branch, local_only)
def enter_branch(root, run_id: str, finding: str, base: str) -> str   # returns the branch name
```

- [ ] **Step 1: Write the failing tests** (each uses a bare repository as `origin`)
  - `test_code_on_the_default_branch_lands_as_pull_requests`: HEAD equals `origin/master`: `kind == "pr"`, base is HEAD's sha.
  - `test_a_branch_ahead_of_the_default_lands_as_commits`: `kind == "commit"`.
  - `test_unpushed_work_on_the_default_branch_itself_is_refused`: local `master` one commit ahead: `LandingError` naming a new branch.
  - `test_no_write_permission_keeps_fixes_local`: runner answers `READ`; `local_only is True`. The same for a `GhError`, and for a queue with `no_pr`.
  - `test_a_fix_run_carries_the_audit_up_to_l3`: state has L1, L2, L2.5 and L3 `done`, each `detail` starting `carried from`; stored L2 holds exactly the one finding; `prefix_tree` is set; `next_owed` is `L4`; L2.6 is not required.
  - `test_a_changed_file_owes_a_new_verdict`: commit a change to the finding's file first; `next_owed` is `L2.5`, and `--stale 1` is accepted there.
  - `test_start_refuses`: parametrized: a dirty tree, a finding that is not next, an open run, an id with a space. For each: `RecordRefused`, the current branch and the queue file are unchanged.
  - `test_a_rebuilt_fix_gets_a_second_branch`: the first branch still points at its old commit, and HEAD is `cca/<run>/F-1-2` at the new base.
  - `test_each_pr_fix_branches_from_the_audited_commit`: after bug 1 committed, starting bug 2 puts HEAD on `cca/<run>/F-2` at the audited commit. In `commit` mode HEAD stays on the branch and holds bug 1's commit.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_fix_runs.py tests/test_landing.py`. Expected: new tests fail.
- [ ] **Step 3: Implement.** Order inside `start`: every refusal first, then `decide` when the queue has no `landing` yet, then the branch, then the state, then `move(..., "fixing")`. "Unchanged" compares the blob of the finding's `file` between the audit run's `base_tree` and the current tree; a mitigation added in another file shows later, because the red test then cannot fail. A git failure after the branch was created switches back and deletes it.
  A rebuilt finding (`rebuilt` true) starts at its entry's new base on `cca/<run>/<finding>-2`, so the first branch and its commit stay as the fixer's brief.
  A DEFERRED `start` on a clean tree whose HEAD is on the default branch enters the branch `cca/<run>/P3`.
- [ ] **Step 4: Run again.** Expected: pass. Record red proofs.
- [ ] **Step 5: Commit** `Open a fix run for one queued finding`

### Task 4: Finish a fix run

**Files:** Modify `cca_checks/pipeline_state.py`, `cca_checks/pipeline_cli.py`, `cca_checks/plugin/hooks/cca_gate_core.py` (`outstanding`, `commit_reasons`), `cca_checks/deferred.py`, `cca_checks/fixaudit_record.py` (`caps`), `cca_checks/plugin/tools/cca_tautology_check.py` (`_planned_p1`). Test: `tests/test_fix_runs.py`, `tests/test_deferred.py`, `tests/test_fixaudit_record.py`, `tests/test_tautology_l5_6_file.py`

**Interfaces:**
- Consumes: Tasks 1 to 3.
- Produces: `pipeline_state.end_fix(kind: str, reason: str, root) -> PipelineState` with `kind` in `("parked", "blocked", "dropped")`; CLI `pipeline end-fix --as <kind> --reason <why>`; `PipelineState.ended: dict | None`; `record("L5", test_cmds=[...])`, CLI `--test-cmd` (repeatable), stored in the L5 entry as `test_cmds` (lists from `shlex.split`).

- [ ] **Step 1: Write the failing tests**
  - `test_l4_may_not_answer_another_finding`: refused, naming both ids.
  - `test_l5_of_a_fix_run_needs_its_test_command`: refused without one; refused for `pytest -q && rm x`, naming the operator.
  - `test_close_needs_exactly_one_commit`: parametrized 0 and 2 commits: refused with the count; 1: closes, and the entry is `committed` with that sha.
  - `test_an_ended_run_closes_once_the_fix_is_reverted`: `end_fix("parked", ...)` with the edit still in the tree: close refused naming the file; after the revert it closes with L5 to L6 unrecorded, and a commit was refused in between.
  - `test_parking_needs_the_attempts`: no outcome row with `attempts`: `end_fix` raises; with it, the entry holds them.
  - `test_aborting_a_fix_run_skips_its_finding`: entry `skipped`, `next_pending` is the following one.
  - `test_a_retried_finding_gets_one_cycle`: entry with `attempts`: `caps(...) == {"F-1": 1}`.
  - `test_a_carried_p1_needs_its_proof_from_the_audit_ledger`: `--no-proofs` refuses in a fix run of a CONFIRMED P1 whose only ledger row is the audit run's, and does not complain of a missing row for a P2.
  - `test_the_newest_run_offered_is_never_a_fix_run`: `deferred_report()` names the audit run; it is not offered while an entry is `pending`, with `continue` in the reason.
- [ ] **Step 2: Run** the four files. Expected: new tests fail.
- [ ] **Step 3: Implement.** For a state with `ended`, `outstanding` returns `[]` when the tree equals `prefix_tree`, else one reason, and `commit_reasons` always refuses. `close` of a FIX run requires `landing.is_clean`, `git rev-list --count <base_commit>..HEAD` equal to 1, and does not call `_capture_pending` unless the queue is `local_only`.
- [ ] **Step 4: Run again.** Expected: pass. Record red proofs.
- [ ] **Step 5: Commit** `Close a fix run on exactly one commit, or on a full revert`

### Task 5: Test merge before a pull request

**Files:** Modify `cca_checks/landing.py`, `cca_checks/pipeline_cli.py`. Test: `tests/test_landing.py`

**Interfaces:**
- Consumes: Tasks 1 to 4 (`test_cmds` of each fix run's L5).
- Produces:

```python
@dataclass
class Check:
    verdict: str            # "clean" | "conflict" | "red" | "untested"
    against: list[int]      # pull requests involved; empty means the default branch itself
    files: list[str]        # conflicting files
    note: str
def test_merge(root, queue: dict, finding: str, *, untested: str = "", timeout: int = 600) -> Check
```

CLI `pipeline queue check <id> [--tests-unavailable "<why>"]`: runs it, moves the entry (`conflict` or `red` against a pull request: `waiting`; against the default branch alone: `pending` on the new base with `rebuilt` true, and `blocked` the second time), and prints the verdict with the exact `git push` and `gh pr create` commands when the pull request may open. In `commit` mode it runs no merge and prints `git push` only when the branch has an open pull request, or `gh pr create` when the queue is finished and it has none.

- [ ] **Step 1: Write the failing tests**
  - `test_two_fixes_of_different_lines_are_clean`: verdict `clean`; HEAD and branch as before.
  - `test_a_real_conflict_names_the_pull_request`: both edit the same line; `conflict`, `against == [7]`, `files == ["app.py"]`; the entry is `waiting` with `waits_for == [7]`.
  - `test_a_changelog_conflict_keeps_both_entries`: both add a line under the same heading of `CHANGELOG.md`: `clean`. The same clash in `NOTES.md` is `conflict`.
  - `test_fixes_that_break_each_other_are_red`: no textual conflict, and a command that asserts on both files fails only on the merge: `red`.
  - `test_commands_that_cannot_run_leave_it_untested`: an executable that does not exist, and `--tests-unavailable`: `untested`, and the note says the combined tests did not run.
  - `test_the_checkout_is_restored_after_a_crash`: the command runner raises `KeyboardInterrupt`; the original branch is checked out, `git status` is clean, no `MERGE_HEAD`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_landing.py`. Expected: new tests fail.
- [ ] **Step 3: Implement.** Detach at the default branch (after `git fetch origin`; a failed fetch is a note, not a refusal), merge each open fix branch in queue order, then this one, `--no-ff --no-edit`. A conflicted path whose name starts with `CHANGELOG` is resolved with `git merge-file --union`. Run each distinct stored `test_cmds` list with no shell. Restore in a `finally`: `git merge --abort` when needed, then the branch.
- [ ] **Step 4: Run again.** Expected: pass. Record red proofs.
- [ ] **Step 5: Commit** `Test-merge a fix with the open ones before its pull request`

### Task 6: Pull requests, the ledger and continuing

**Files:** Modify `cca_checks/landing.py`, `cca_checks/pipeline_cli.py`, `cca_checks/pipeline_state.py`. Test: `tests/test_landing.py`, `tests/test_bugs_pending.py` (or the file that tests `pending.capture`)

**Interfaces:**
- Consumes: Tasks 1 to 5; `bugs.pending.capture(root, run_id, verdict)`.
- Produces:

```python
def opened(root, run_id: str, finding: str, pr: int, run: Runner = gh) -> dict
def refresh(root, run: Runner = gh) -> list[dict]     # one action per finding that can move
```

CLI: `pipeline queue` (print the queues and the next command), `queue opened <id> --pr <N>`, `queue refresh`, `queue update <id>`, `queue skip <id> --reason`, `queue pause --reason`, `queue resume`, `queue stop --reason`.

- [ ] **Step 1: Write the failing tests** (a fake `Runner`, no network)
  - `test_opened_checks_that_the_pull_request_holds_the_commit`: the PR's commits lack the entry's sha: `LandingError`, entry still `committed`.
  - `test_the_run_is_captured_when_its_pull_request_opens`: nothing under `pending/` after close; one record after `opened`; a `waiting` finding has none.
  - `test_a_rebuilt_fix_is_captured_once`: the first run closed as `waiting`, a second run replaced it: one record, of the second run.
  - `test_a_local_only_fix_is_captured_at_close`.
  - `test_a_squash_merged_blocker_releases_the_waiting_fix`: blocker state `MERGED`, its commit not an ancestor of the default branch: `refresh` lists the waiting finding with action `check`.
  - `test_refresh_retries_parked_and_skipped`: a `parked` one once, a `skipped` one, a `blocked` one never.
  - `test_update_merges_only_changelog_conflicts`: an open pull request conflicting only in `CHANGELOG.md` gets a merge commit on its branch; one conflicting in `app.py` is reported and its branch is unchanged.
- [ ] **Step 2: Run** the files. Expected: new tests fail.
- [ ] **Step 3: Implement.** In `commit` mode `opened` accepts the branch's one pull request for every entry. `refresh` reads each queue's pull requests with `gh pr view <N> --json state,mergeable,commits`.
- [ ] **Step 4: Run again.** Expected: pass. Record red proofs.
- [ ] **Step 5: Commit** `Track each fix's pull request and continue a queue`

### Task 7: The Stop hook and the argument guard

**Files:** Modify `cca_checks/plugin/hooks/cca_gate_core.py`, `cca_checks/plugin/hooks/cca_stop_guard.py`, `cca_checks/pipeline_state.py` (`_registry` in `close`). Test: `tests/test_stop_guard.py`, `tests/test_audit_fix_args_guard.py`, `tests/test_pipeline_guard.py`

**Interfaces:**
- Produces in the core: `open_queue(root) -> tuple[pathlib.Path, dict] | None` (standard library only; an unreadable file is `None`), `registered_queue_roots() -> list[pathlib.Path]`; `AUDIT_KEYWORDS` gains `continue` and `no-pr`. `registered_roots()` keeps its meaning, so the commit guard is unchanged.

- [ ] **Step 1: Write the failing tests**
  - `test_a_pending_queue_holds_its_session_three_times`: no open run; three blocks naming the next finding and `pipeline queue`, the fourth allows and logs `STOPPED_INCOMPLETE`.
  - `test_a_queue_does_not_hold`: parametrized: paused, stopped, only `waiting` entries, another session's queue below this directory, a truncated file.
  - `test_an_open_queue_blocks_no_commit`: with a queue and no open run the commit guard exits 0.
  - `test_continue_and_no_pr_are_arguments`: a prompt `/audit-fix hunt a.py no-pr` with a call lacking `no-pr` is refused.
- [ ] **Step 2: Run** the three files in parallel. Expected: new tests fail.
- [ ] **Step 3: Implement.** The hook judges the open run first; only without one does it look at the queue. `close` keeps the root registered while its queue is unfinished; `queue stop` and the last move out of `pending` unregister it.
- [ ] **Step 4: Run again,** with `tests/test_opencode_gate.py`. Expected: pass. Record red proofs.
- [ ] **Step 5: Commit** `Hold a session whose fix queue is unfinished`

### Task 8: The prompts

**Files:** Modify `cca_checks/plugin/commands/audit-fix.md`, `cca_checks/plugin/codex/cca-audit/SKILL.md`, `cca_checks/plugin/opencode/commands/audit-fix.md`, `cca_checks/plugin/agents/cca-architect-reviewer.md`. Test: `tests/test_per_bug_prose.py`, and the existing prose tests

- [ ] **Step 1: Write the failing tests.** Each slices one section, as `tests/test_pipeline_prose.py` does.
  - Contract table: rows for `pipeline start --mode FIX`, `pipeline queue check` and `pipeline queue opened`.
  - Arguments: `continue` and `no-pr` documented; every word of `AUDIT_KEYWORDS` appears as an argument.
  - Step 3 says P1 and P2 go to `queue` and shows `--queue <N>`.
  - A new section `## The fix queue` gives the loop in order: start, Steps 4 to 6, commit, `pipeline close`, `queue check`, push, `gh pr create`, `queue opened`, next finding.
  - The loop hands a rebuilt finding's fixer `git show <first commit>`, and a parked one its `attempts`; it ends with `git switch <start_branch>`.
  - Step 5.4 says a sibling site that is itself a queued finding is left to that finding's run, with a `not_applicable` disposition naming its id.
  - It says uncommitted work is committed only after one question to the user, before the first fix run.
  - Step 6 says BLOCKED ends that finding with `pipeline end-fix --as blocked`, and the architect prompt says a FIX run holds one finding.
  - Second Pass says P1 and P2 are queued there too.
  - The Codex skill and the opencode command name the same loop and `continue`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_per_bug_prose.py`. Expected: fail.
- [ ] **Step 3: Write the prose.** Keep Steps 4 to 6 as the reference for any fix run; the queue section points at them and repeats nothing. The pull request title is `fix(<scope>): <claim in one line> (<finding id>)`; its body states the bug, the fix, the red proof, the architect's verdict and `Backlog:` lines. The report lists each finding with its status and pull request. Update the existing prose assertions that describe one shared commit, naming the design in the commit message.
- [ ] **Step 4: Run** every prose test: `python -m pytest -q tests/test_per_bug_prose.py tests/test_pipeline_prose.py tests/test_fixaudit_prose.py tests/test_access_control_prose.py`. Expected: pass.
- [ ] **Step 5: Commit** `Tell the pipeline to fix one bug at a time`

### Task 9: Documents, a real run and the gates

**Files:** Modify `README.md`, `docs/configuration.md` (run files: `queue.json`), `docs/feature-map.md`, `docs/pipeline-diagram.md`, `CHANGELOG.md`, `docs/retired-records.md`. Create `docs/preregistrations/2026-12-25-per-bug-fix-runs.md` with `/preregister`

- [ ] **Step 1: Update the documents.** The changelog entry's bold sentence: "`/audit-fix` fixes each P1 and P2 in its own run, commit and pull request." It says that pushing is new, that `no-pr` turns it off, and what each extra bug costs.
- [ ] **Step 2: Pre-register** the measures of the spec's "Checking that it works" (baseline: 1.33 confirmed fix audit findings per fix over 38 runs) and commit it before Step 3.
- [ ] **Step 3: Exercise it for real** in a scratch repository with a local bare `origin` and two planted bugs in one file, one P1 and one P2, through the package commands: audit records, two fix runs, the test merge, `continue`. `gh` is replaced by a stub that logs its arguments, so nothing is published. Keep the transcript in the scratchpad and quote its results in the pull request.
- [ ] **Step 4: Run the gates:** `ruff check cca_checks tests`, `python -m pyright` and `python scripts/check_docs.py` here, in parallel; the full `pytest -q` on VPS2; `tests/test_check_docs.py` here.
- [ ] **Step 5: Retire** the design and this plan by the rule in `docs/retired-records.md`, unless a test or live document cites them.
- [ ] **Step 6: Commit** `Document per-bug fix runs`

Installing the result into `~/.claude` and releasing a version are separate steps, taken only when the owner asks.
