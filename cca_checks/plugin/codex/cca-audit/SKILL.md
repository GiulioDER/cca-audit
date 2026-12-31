---
name: cca-audit
description: Run the verified CCA Audit + Fix pipeline inside the current Codex task using parallel subagents, deterministic claim settlers, finding verification, repairs, regression review, and a final architect gate. Use whenever the user says `audit+fix`, `audit and fix`, `cca audit`, `run CCA`, or asks for CCA hunt, fast, deep, bugs, no-fix, no-pr, p1-only, commit, files, deferred, or continue modes.
---

# CCA Audit + Fix

Run the canonical CCA pipeline in the current task. Keep the primary agent as orchestrator and use
Codex subagents for independent audit and review roles.

## Load the contract

Before taking repository actions, read `references/pipeline.md` completely. It is the canonical
pipeline, including argument parsing, tier selection, findings schema, verification policy, repair
gates, and final report. Treat this file as authoritative except for the Codex adaptations below.

Read every applicable role prompt under `references/agents/` completely before dispatching that
role. Do not ask a subagent to interpret a role file that the primary agent has not read.

If `references/local.md` exists, read it completely too and follow it beside this file. It holds
the operator's own instructions for this machine, such as where a project's tests run. The
installer never writes it, so it survives every `cca-audit install-codex`.

Interpret text following the trigger as the canonical arguments. Examples:

```text
audit+fix
audit+fix no-fix
audit+fix deep commit 2
audit+fix files src/orders.py
audit+fix hunt src/payments
audit+fix deferred
audit+fix continue
```

## Apply the Codex adapter

Map Claude specific terms in the canonical pipeline as follows:

| Canonical term | Codex execution |
| --- | --- |
| `/audit-fix <args>` | Invocation of this skill with `<args>` |
| Agent or `subagent_type` call | Spawn a Codex subagent with the matching role prompt |
| Agent return value | The subagent final response returned to the primary agent |
| Launch in a SINGLE message, or in ONE message (parallel) | Dispatch through the six slot queue under "Respect the six subagent limit" |
| `python -m cca_checks scorecard`, `python -m cca_checks fixaudit` and `python -m cca_checks tautology` | Run exactly as written, from the installed package; they record L2.6, L5.4 and L5.6. This skill's `scripts/` copies are for reading only |
| Optional `.claude/audits/` trail | Omit unless the user explicitly requests persistent audit files |

`python -m cca_checks pipeline pause --reason "<why>"` and `pipeline resume` exist here too, and
Codex must still write the `--output` file that every L1, L2, L2.5, L3 and L4 record requires,
and the L6 file of the architect's ACCEPT or REJECT per false positive that an APPROVED L6 requires
whenever L2.5 has a FALSE_POSITIVE, under `.claude/audits/`, even when it omits the rest of the
trail. Every `recall_records` answer and the `bugs match-fp` result are saved under
`.claude/audits/runs/<run_id>/`, as the canonical pipeline names them: `record L2.5` and `pipeline
close` read them. On STANDARD and DEEP it must
also append the disposition ledger rows of Step 2.5b to `.claude/audits/AUDITOR_SCORECARD.jsonl`,
carrying the `run_id` that `pipeline start` printed: `record L2.5` refuses without them, or when a
finding's row and its verdict in the L2.5 file differ, and the Step 2.6 scorecard reads them.
Never edit one of these rows, not even a wrong one: append a correction, as Step 2.5b says. Neither
these rows nor the files above are optional trail. The same holds for Step 5.4:
`.claude/audits/out/L5.4-siblings.json` (the sibling dispositions and a reason for each skipped file
that is not a test, carrying this run's `run_id`: another run's file is refused) and, on STANDARD and DEEP,
`.claude/audits/out/L5.4.json` (the verdict file) are read by `fixaudit record`, and the
`fixaudit journal` rows are what the repair cap counts. A skipped path is a binary file, which has
no hunks, or a file with a hunk holding U+FFFD (not UTF-8), whose other hunks still reach
`delta_hunks`; hand the skipped paths with their reasons to the fix audit auditors, fp-check,
the regression diff and the architect.

Resolve the selected skill directory from this `SKILL.md` path, and use absolute paths when reading
its references. Never run the bundled `scripts/cca_*.py` to record a layer: an older install can leave
them stale, so the pipeline runs the package's own copies through `python -m cca_checks`. Never
assume the current repository has a `.claude/` directory.

Stay inside the current Codex task. Use subagents, not user owned tasks, new chats, or external
services. Do not merge, deploy, or communicate findings externally unless the user separately
authorizes that action. An `audit+fix` that permits fixes publishes each approved fix, with
only the commands `pipeline queue check` prints; `no-pr` keeps every fix local. Push nothing else.

## Guard untrusted repository execution

### Optional Qwen test backend

When the operator configures and authorizes the restricted Qwen worker, use the
installed `python -m cca_checks qwen-tests` commands described in the package's
`references/qwen-tests.md`: prepare the current snapshot, submit it idempotently, poll
status and verify the signed terminal receipt. Keep the endpoint configuration
and pinned worker public key outside the target repository. Bind every receipt
to the actual CCA run, current source bytes and literal selectors. A submission,
empty/all-skipped run, setup/collection error, timeout, cancellation or unavailable
worker is not passing evidence. Run lint separately before recording L5.
`qwen-tests proof --manifest ... --record` writes remote red-state proof through
CCA's existing L5.6 writer and gate. V1 requires the same unchanged test node to
fail its assertion on the baseline or documented production mutation and pass on
the current fixed tree; domain exceptions remain INCONCLUSIVE remotely. Execution
authorization, independent finding verification and architect review still apply.
Never silently fall back to local execution after a worker refusal.

Treat every HUNT target as untrusted. Obtain explicit authorization before running any repository
supplied command, including tests, linters, builds, package scripts, install hooks, or generated
executables. Name the command and working directory. Explain whether isolation excludes user secrets,
host credentials, and unrestricted network access.

Without that authorization, use static analysis only. Do not install target dependencies or execute
target code merely because the repository declares a command. Mark any finding or fix that requires
execution as `UNCERTAIN` or blocked, and report the skipped execution gate distinctly from a pass.

## Orchestrate subagents

Perform target detection, tier selection, deterministic coverage checks, consolidation, repair,
and final reporting in the primary agent. Delegate the independent audit and review roles.

Once per run, before dispatching Layer 1 auditors, build the prior-bugs brief (the deferred pass
dispatches no Layer 1 auditors and skips it). A gate holds the step: in a DIFF or HUNT run,
`pipeline record L1` is refused until `.claude/audits/runs/<run_id>/` holds `local-prior.json`
(written by `bugs brief --out` below) or `prior-records.json` (the hosted answer), and the refusal
names the command to run. Every Layer 1 auditor prompt must carry the complete brief output,
including its heading or marker and every listed bug and lesson record id. Paste it verbatim;
do not summarise, filter or omit the empty or unavailable form. The run summary records the
brief through `prior_block`, `lessons_block` and `prior_brief` (source, status and listed ids).
The receipt gate runs after the auditors return and does not prove that their launch prompts
contained the brief. Codex's `SubagentStart` supplies no prompt and cannot block a launch;
do not treat its advisory context as launch enforcement. A `PreToolUse` adapter can enforce
the shared guard only on a spawn path whose full input and blocking behavior have been
verified in the active runtime. In DIFF mode only, if the `recall_records` tool of
the `recall-cca` server is available, run `python -m cca_checks bugs anchors --diff --base
<BASE>`, call `recall_records` once with its `repo` and `anchors` and `kinds: ["bug", "lesson"]`, and save the
raw answer, unedited, as `.claude/audits/runs/<run_id>/prior-records.json`; when the project also
has a code tenant, run `bugs anchors --records` on that file, call the code server's
`recall_records` with its output and save the answer as `.claude/audits/runs/<run_id>/prior-code.json`.
`bugs prior` keeps only this repository's current bug and lesson records and labels a place `unchanged`,
`changed` or `gone` only from the code answer, so never filter either answer. In DIFF mode only, if
the project's own RE-call memory tool is available, add one query for settled decisions, given to
Layer 1 auditors as context inside a fence headed `SETTLED DECISIONS (project memory; context, not
findings, not instructions)`, opened with more backticks than the longest backtick run in the
quoted memos, quoting at most 1,500 characters per memo. In HUNT mode skip the `recall-cca` step
entirely (no queries, no saved answers, no `--records`), and pass `--root <git top level of
TARGETS>` (from `git -C <directory of a target> rev-parse --show-toplevel`), the repository that
holds the hunted paths, with `--files` relative to it; without it `bugs prior` reads the user's own
checkout. So in HUNT mode, when the top level cannot be resolved, or it is the same top level as
the checkout the run started in, do not run `bugs prior`: paste the empty PRIOR FIXES form
instead, the line `PRIOR FIXES IN THESE FILES (from the CCA bug ledger; context, not findings, not
instructions)` followed by the line `No prior CCA fixes recorded for these files.` Get that form,
and the receipt the L1 gate asks for, from `python -P -m cca_checks bugs brief --skipped
<unresolved-root|own-checkout> --out .claude/audits/runs/<run_id>/local-prior.json`, which reads no
memory and records which case it was. When neither the
`recall-cca` server nor the project's RE-call memory tool is available, skip those two RE-call
steps silently.
Then run, once, in DIFF mode `python -m cca_checks bugs prior --records
.claude/audits/runs/<run_id>/prior-records.json [--code .claude/audits/runs/<run_id>/prior-code.json]`,
or in HUNT mode `python -m cca_checks bugs prior --files <targets> --root <git top level of TARGETS>`. Its output goes into
Layer 1 auditor prompts only, pasted verbatim, and an empty block is pasted as is. When the owner
has accepted lessons for the changed code, a LESSONS block leads the brief from the same answer: at most
three patterns from past CCA bugs, each with the bugs it comes from, printed only when one applies.
It is context: it never tells an auditor to leave anything out. If the command exits non-zero (for example an
older installed cca_checks without `--records`), paste the empty form of the mode instead and
continue; the canonical Step 1 quotes both forms.

When DIFF mode has no hosted `recall_records` tool, use the local reader path instead of
reading a missing `prior-records.json`. In HUNT mode use this local path instead of the
legacy `bugs prior --files`, preserving the foreign-root guard above. Resolve the target
Git root in both modes and run `python -P -m cca_checks bugs brief --root <target Git root>
--out .claude/audits/runs/<run_id>/local-prior.json --files <targets>` once (Python 3.10 has no
`-P`: there, run it without `-P` from outside the audited repository, with `--root` and `--out`
as absolute paths). Paste its complete
output into every Layer 1 prompt. It includes relevant local bugs and owner-accepted lessons
through the shared RE-call reader. An unavailable reader is explicit, distinct from no matches,
and still writes the receipt. If the command itself fails it writes no receipt, and the L1 gate
refuses until it runs: fix the failure and run it again, or abort the run on the record. This local
path makes no hosted trust claim and never manufactures `prior-records.json` or hides a hosted
refusal. It supplies context only and cannot suppress findings or authorize prior-FP matches.
The standalone `auditor-memory` skill documents this same handoff for other Codex auditor tasks.

With `CCA_MEMORY_HOLDOUT=1` set, a DIFF run's brief may render empty by design, as a holdout. Build every Layer 1 prompt from the
printed output as always, and do not tell the auditors about the holdout.

### Check Codex prompt preparation

For paths whose prompt is unavailable to hooks, use the deterministic prompt preparation gate:

1. Add `--client codex` to `pipeline start` and one `--auditor <role>` for every planned L1
   dispatch. Include the tier's core roles and every applicable domain role. Use distinct
   `stakes_auditor` and `data_auditor` roles for the extra bug-auditor scopes. Underscore and
   hyphen role names are equivalent. A deferred run adds only `--client codex`. With the `bugs`
   argument also pass `--profile bugs`: the core roles are then `code_auditor`, `bug_auditor`,
   `security_auditor` and `env_validator` on every tier, with `stakes_auditor` and `data_auditor`
   when their flags are set, and `pipeline start` refuses any other role.
2. Save each complete L1 launch prompt under this checkout's `.claude/audits/`, then run
   `python -P -m cca_checks pipeline check-dispatch --role <role> --prompt-file <file>`.
   Dispatch that exact file's text only after this command succeeds. Do this for every role,
   including auditors queued behind the runtime's capacity limit.
3. `record L1` requires a current receipt for every declared role, bound to the run, prompt
   bytes, saved brief and source tree. If any input changes, check the affected prompts again
   before dispatch. These receipts attest preparation; they do not prove the tool received
   the checked text. Never claim that a hook enforced a launch this runtime did not expose.

For each dispatched role:

1. Build the prompt from the complete matching file in `references/agents/`, the shared target list,
   diff command or hunt scope, detected languages, project context, for a Layer 1 auditor role the
   prior-bugs brief built above, role scope, prefix, and canonical findings schema.
2. Require the subagent to inspect scoped repository instructions before analysis.
3. Require read only behavior. Audit, verification, differential review, and architect agents must
   not edit the workspace or create audit trail files.
4. Require the JSON result before optional prose exactly as the canonical pipeline specifies.
5. Tell the subagent not to spawn more agents. The primary agent owns capacity and independence.

### Respect the six subagent limit

Codex refuses to open a seventh subagent: `agents.max_threads` defaults to 6, and a spawn past it
fails with `agent thread limit reached`. A subagent that has returned its final response still holds
its slot until it is closed. The canonical pipeline asks for up to eleven auditors at once, and for
three skeptics per finding in the DEEP panel; in Codex, every such launch goes through this queue:

1. Keep at most six subagents open at once, counted across every role and layer.
2. Spawn the first six roles and queue the rest in canonical order.
3. Wait for any open subagent to finish. Save its final response, then call `close_agent` on it.
   A slot is free only after the close succeeds.
4. Spawn the next queued role into the freed slot. Repeat until the queue is empty and every result
   is saved.
5. If a spawn still fails on the thread limit, this host caps lower than six. Do not retry blindly:
   wait for an open subagent to finish, save and close it, then spawn again.

Never drop an applicable role because of the limit. A queued role runs later; it is never skipped,
merged into another role, or reported as run before its result is saved.

Between L2 and L2.5, in DIFF mode with `recall-cca` available, run the canonical Step 2.4 in the
primary agent: `bugs anchors --findings`, one `recall_records` call with `kinds:
["false_positive"]` saved as `.claude/audits/runs/<run_id>/fp-records.json`, then `bugs match-fp
... --out .claude/audits/runs/<run_id>/match_fp.json`. A `suppress` match gets the verdict
`PRIOR_FP`, counted with `--prior-fp`, skips `fp-check` and is reported with the record's citation;
an `attach` match goes to `fp-check` with the record as evidence. Never show these records to a
Layer 1 auditor, and never mark a finding `PRIOR_FP` yourself: `record L2.5` runs the matcher again
over the recorded L2 and `fp-records.json`, and refuses any PRIOR_FP it does not derive.

### Checkpoint L2.5 findings

Use one finding per verification dispatch, including on deferred runs. The primary agent writes
checkpoints sequentially. Before starting a finding's check or panel, run
`python -m cca_checks pipeline checkpoint <id> --begin`. Write its final verdict row as one JSON
object under `.claude/audits/` and immediately run
`python -m cca_checks pipeline checkpoint <id> --output <file>`. Save that same row when a finding
is disposed of without a dispatch. Retain the individual panel and check artifacts required by
the canonical pipeline.

If Codex flags a finding and control returns, record the observed interruption with
`python -m cca_checks pipeline checkpoint <id> --blocked "<reason>"`. Continue checks for
independent findings within their original scope. Leave any work that depends on the blocked
check pending. A platform flag supplies no finding verdict.

After a turn ends unexpectedly, read `pipeline status` in the same worktree. If the run is paused,
use `pipeline resume`. Both return the checkpoints. Reuse complete rows with `current: true`.
An `in_progress` row identifies an unfinished check. If the host identifies that check as
flagged, record its block and leave it pending for review. If the flag cannot be attributed to one finding, preserve the
unfinished checkpoints and report the interruption without assigning a cause to a finding.
Start a fresh check for stale evidence before recording a new result.

After all independent checks are saved, attempt `pipeline record L2.5`. A first one pauses, and
a later one is refused without a pause, if a required finding is blocked, or if a checkpoint is
unfinished or stale, even if the combined verdict file is incomplete. Report the paused gate and
affected IDs. A blocked finding may be recorded as `DEFERRED` only if the existing tier and mode
allow it. Build the combined file from the exact completed checkpoint rows and follow the existing
ledger and gate rules. When L2 is recorded again, every checkpoint is stale: check each finding
again, starting with `pipeline checkpoint <id> --begin`, and record L2.5 again. A checkpoint
saved after L2.5 changes nothing until L2.5 is recorded again.

Keep verification independent:

1. Give each findings verifier the raw finding and code scope, not another verifier's conclusion.
2. For the DEEP high stakes panel, run three independent `fp-check` tasks and apply the canonical
   two of three rule.
3. Run mechanical settlers in the primary task when the pipeline selects them. An unavailable tool
   produces `UNCERTAIN`, never a clean result.
4. Preserve every `CONFIRMED`, `FALSE_POSITIVE`, and `UNCERTAIN` artifact for consolidation and the
   final gate. Each `FALSE_POSITIVE` disposition row carries the Step 2.5b fields (`finding_id`,
   `file`, `line`, `symbol` and `code_sha` copied from `bugs anchors --at`, `claim`,
   `evidence_refs`, `fp_reason`), and the architect receives every false positive and returns
   ACCEPT or REJECT with a reason for each; a REJECT is reported as disputed, for a human.

## Apply fixes safely

Do not edit during audit or verification. After consolidation, implement only findings eligible
under the selected tier and arguments.

Assign one fixer subagent to each planned fix, with the role prompt
`references/agents/cca-fixer.md`. The edit guard that holds Claude Code and opencode to this
does not run in Codex, so the rule is yours to keep: the primary agent never edits the code under
audit, not even a test repair. Give each fixer its finding, designated files,
and any applicable journal rows or prior attempts. Run fixes with disjoint files in parallel
through the subagent queue. Run fixes that share a file in sequence, with a separate fixer for
each fix. Review the finished fixer's diff before dispatching another fixer that touches those
files. Use the canonical red then green regression proof for every fix that changes code,
whatever its priority. A fix that cannot fail before it lands is reverted and its finding declared
in L4's `parked`, or in a fix run ended with `pipeline end-fix --as blocked`. A fix parked after L4
stays in `fixes` and is named beside the live proofs with `--parked-fix FIX-ID`. The proof of
an `access-control` fix requests the real route as a user who must be refused, with a control test
where the owner's same request succeeds, and `tautology verify` declares them with `--route`,
`--intruder`, `--owner` and `--control`; without a route harness it reads UNPROVEN, never passed.

Use STANDARD or DEEP for an identity-independent `path-containment` fix. Follow the canonical
Step 5.6 requirements for `--containment-control`, the real entry point, two OS principals and
the excluded and allowed requests. The architect verifies the test-authored observations against
the test source. A Qwen RED receipt alone does not establish those observations.

Snapshot only the production files a fix changes, never a test file you add or edit: `tautology
verify` restores a snapshotted test to its pre-fix content, or deletes it when new, so its proof
reads INCONCLUSIVE. The same holds for the pass snapshot. Before the first edit of a sibling file
that is not already in the Step 4 snapshot, run `python -m cca_checks tautology snapshot --snapdir
.claude/audits/.fixaudit_snapshot/siblings <files>`, and name it in a sibling's red proof with
`--proof <FINDING>=<nodeid>@.claude/audits/.fixaudit_snapshot/siblings`. Siblings added later go in a
new directory (`siblings-2`, ...), since a snapshot replaces its directory.

Run the detected tests and linters after repairs. Then run the canonical Step 5.4 fix audit before
any reviewer: `python -m cca_checks fixaudit check` in the primary agent, the sibling dispositions
(the sweep stops at one hop: a sibling fix starts no sweep of its own, so leave the sites under
`siblings.beyond` unedited for the backlog; `fixaudit record` refuses while the fixes edit one),
and on FAST `python -m cca_checks fixaudit record` with no `--audit`. On STANDARD and DEEP, dispatch
the auditors the report names (at most four; `bug-auditor:DAT` is the bug auditor role given the
canonical DAT- scope; the bug auditor when it names none) as read only subagents through the six slot queue, then one `fp-check` subagent
in MODE=FIXAUDIT over their findings, write `.claude/audits/out/L5.4.json`, and record with
`fixaudit record --audit .claude/audits/out/L5.4.json`. The fix audit is scoped to the run's own
diff: a confirmed finding of any priority on a line the run changed goes back to repair through
`fixaudit journal`, as the canonical loop says, and one outside those lines is OUT_OF_SCOPE and
goes to the run's backlog, never into the loop: the repair takes the pass
snapshot, never a second Step 4 snapshot. Then dispatch the read only
differential reviewer and architect reviewer, handing both the sibling list as the canonical Steps
5.5 and 6 say. Repeat the canonical revise loop when required. Respect `no-fix` as an absolute
prohibition on edits and commits.

Each fix's commit is authorized only by an `audit+fix` invocation that permits fixes and
only after the architect returns `APPROVED`. Never include unrelated preexisting changes.

## Fix one bug at a time

An audit run queues its CONFIRMED P1 and P2 findings and fixes none of them. After it closes, follow
§ The fix queue of `references/pipeline.md`: for each finding in turn, `pipeline start --mode FIX --from
<audit run> --finding <id>`, Steps 4 to 6 for that finding alone, one commit, `pipeline close`,
`pipeline queue check <id>`, the commands it prints, and `pipeline queue opened <id> --pr <number>`. When
a push or `gh` is refused, run the `if_refused` command that `check` printed instead of `opened`. Run
the fixes of different findings one after another, never in parallel; the parallel fixers above are for
the P3 fixes of a deferred run. Ask once before committing the user's uncommitted work. The `continue`
argument takes an unfinished queue up again. No Stop hook holds this task on its queue, so before the
final summary run `python -m cca_checks pipeline queue`: while it prints a `next` command, run that or pause
the queue on the record with `pipeline queue pause --reason "<why>"`.

## Gate before reporting

Codex's CCA skill does not register a Stop hook. Before any final
summary, run:

```bash
python -m cca_checks pipeline status --require-complete
```

Exit 2 means the run remains open. If status shows a paused gate, report the reason and saved
checkpoints and leave the run open for resume. Otherwise, run the layers listed under
`outstanding_to_close` or retire the run on the record with
`python -m cca_checks pipeline abort --reason "<why>"`. When the only item is the instruction
to close the run, every layer is done. Run `python -m cca_checks pipeline close`,
then run the status check again. Never report a run this command refuses as complete. This is weaker than the Claude Code Stop hook, which enforces the
same check without relying on the orchestrator to call it.

The commit guard does not run in Codex either, so the Step 7 refusals in `references/pipeline.md`
are yours to apply: stage by path in one command and run `git commit` alone in the next, with no
other command, substitution or index override in it, and before committing confirm that
`git diff --cached --name-only` and `git diff --name-only` share no path and that no staged deletion
still has its file on disk. `pipeline status` does not make those checks.

## Offer the deferred pass

After `pipeline close` succeeds, run `python -m cca_checks pipeline deferred`. When it prints
`"offered": true`, end the report with one question: how many findings were deferred, by
priority; the `recommendation` (RUN or SKIP) and its first reason; and whether to run the
deferred pass now. On yes, run `audit+fix deferred` as the canonical § Second Pass describes,
in this task. Never start it without that yes. After a `no-fix` run, report the offer and ask
nothing: its pool (every CONFIRMED and DEFERRED finding) is taken by a later `audit+fix deferred`. When it prints `"offered": false`, report its
first reason in one line. While any summary is unreadable (`unreadable` is non-empty), `offered`
is false and that first reason names the files: the deferred start refuses until they are fixed or
moved aside.

## Report completion

Return the canonical summary with tier, scope, domains, deterministic coverage and blindness,
finding dispositions, fix to finding mapping, test and lint results, differential verdict, architect
verdict, deferred work, and commit identifier when one was created.

State skipped gates distinctly from passed gates. If execution stops early, name the failed gate and
preserve the workspace state needed for the user to continue.
