# Per-bug fix runs: each P1 and P2 is fixed, approved and landed on its own

> This is a record. It is the design behind a change, true as of its date, and it is not an instruction. What is current is in the live documents named in [AGENTS.md](../../../AGENTS.md).

Date: 2026-12-25. Status: approved by the owner, 2026-12-25.

Items marked **(owner)** were decided by the owner in conversation. Items marked **(call)** are the
author's proposals, open to correction.

## Intent

Today `/audit-fix` plans every CONFIRMED P1 and P2 into one Layer 4, every later gate judges the
combined diff, and the run ends in one commit. The owner wants each bug fixed on its own, up to the
architect's approval, then committed and put in a pull request, before the next bug starts
**(owner)**. The reason: a narrow diff stays on the original finding, introduces fewer new bugs and
is easier to approve **(owner)**.

Evidence, measured 2026-12-25 over the 38 stored runs on this workstation that have an L3, an L4
and at least one kept fix audit pass:

| fixes planned | runs | fix audit passes per run | confirmed fix audit findings per fix |
|---|---|---|---|
| 1 | 4 | 1.0 | 0.25 |
| 2 to 3 | 13 | 1.92 | 0.79 |
| 4 to 6 | 9 | 2.67 | 1.50 |
| 7 or more | 12 | 3.5 | 1.43 |

This is a correlation over few single-fix runs; larger runs may have held harder bugs.

## Goals

- One finding per fix run, one commit per finding, enforced by code and not only by the prompt.
- Every gate a fix owes today (L4, L5, L5.4, L5.5, L5.6, L6) still applies to each fix.
- One bug that cannot be fixed does not hold back the others.
- A stopped session can pick up where the queue was.

## Non-goals

- P3 findings: deferred as today, and fixed together by the deferred pass.
- Merging. A person merges every pull request.
- Running fixes in parallel. Bugs are taken one after another.
- opencode's LITE tier (`/cca-lite`), which already works one finding at a time inside its run.

## Anti-goals

- A gate weakened to make the extra runs cheaper.
- A pull request opened on a repository the user cannot push to, or one that upstream did not ask for.
- A fix that is reported as landed but never reaches the default branch.

## Approaches considered

1. **A separate fix run per finding (chosen).** The audit run ends with a queue; each queued finding
   gets its own gated run. Reuses the run state and the gates; the bug ledger changes only in when
   a run is captured (§ 6).
2. **A loop from L4 to L7 inside one run.** Rejected: the run state holds one record per layer, so
   the gate core, the commit guard, the Stop hook, `close` and the bug ledger would all need a
   per-finding dimension.
3. **Prompt changes only.** Rejected: nothing would enforce one finding per commit, and this
   repository exists because prose alone did not hold.

## How a run goes

```
audit run     L1 > L2 > L2.5 > L2.6 > L3 (queue: BUG-003 P1, SEC-001 P2, CODE-004 P2) > L6 > close
fix run 1     BUG-003   L4 > L5 > L5.4 > L5.5 > L5.6 > L6 APPROVED > commit > close > PR
fix run 2     SEC-001   ... parked after 3 cycles > reverted > close
fix run 3     CODE-004  ... APPROVED > commit > close > conflicts with BUG-003's PR > waiting
report        1 PR open, 1 waiting for it, 1 parked; P3s offered to the deferred pass
later         /audit-fix continue, once BUG-003's PR has merged
```

### 1. The audit run

Unchanged through L2.6. At L3 the plan file gains a third list, `queue`:
`{"to_fix": [], "queue": [...], "deferred": [...]}`, recorded with a new `--queue <N>`. Every
CONFIRMED finding is in exactly one list. LITE keeps its own plan file and is exempt.

- CONFIRMED P1 and P2 go to `queue`, P1 first, then L2 order. `record` refuses a P1 or P2 in
  `to_fix`. Under `p1-only`, P2 goes to `deferred` as today.
- In a normal run `to_fix` is empty, so no fix layer is owed. L6 is still owed, as in any run that
  fixes nothing today: it accepts or rejects the false positives, once for the whole audit.
- In a deferred run the pool's P3 findings stay in `to_fix` and are fixed there together; its P1 and
  P2 findings (parked ones, `p1-only` leftovers, everything a `no-fix` run confirmed) are queued
  **(call)**. The deferred run closes with its P3 commit before the queue starts. That commit lands
  by the rules of § 3 as one queue entry of its own, `P3`: its own branch and pull request, or one
  commit on the audited branch. In the first case the bugs of the queue still branch from the audited
  commit, not from the P3 commit.
- `close` writes the queue to `runs/<audit run>/queue.json`.

### 2. A fix run

`python -m cca_checks pipeline start --mode FIX --from <audit run> --finding <id>`

- It takes the tier of the audit run. `start` refuses a finding that is not next in the queue, a
  second open run, and a working tree with uncommitted changes.
- `start` fills L1, L2 and L3 itself from the audit run, for that one finding, and stores the
  pre-fix tree. No agent runs for them, and L2.6 is not owed.
- L2.5 is carried over while every file the finding cites is byte-identical to the tree the audit
  read. If one changed, L2.5 is owed and one `fp-check` judges the finding again; STALE or
  FALSE_POSITIVE closes the run with no fix and the queue moves on. The verdict of the audit run is
  the only one the scorecard counts for a carried finding, so no auditor is credited twice; where
  Step 5.6 looks for this run's CONFIRMED ledger rows, it reads the audit run's row of the finding.
- L4 to L6 run as written today. `record L4` refuses an entry that answers another finding.
- A sibling site of the same defect is still fixed in this run. A sibling site that is itself a
  queued finding is left to that finding's own run, and its disposition says so **(call)**.
- `close` requires exactly one commit since `start`, except for a run that ends without a fix:
  parked, BLOCKED or dropped. Those close when the tree is back at the pre-fix tree and the reason is
  stored, without the later layers, which would only judge an empty diff **(call)**.

**Parked.** At the existing cap of 3 repair cycles the fix is reverted and the finding stays in the
queue as `parked`, with its attempts. It does not join the deferred pool, which can be taken only once
and could already be gone. `/audit-fix continue` gives it the one further cycle a parked finding gets
today, with those attempts as the fixer's brief; if that fails too, it goes to a human. A finding that
was already parked when it entered the queue gets that one cycle and no more **(call)**.

**BLOCKED.** An L6 BLOCKED stops the whole run today. Here it stops that finding only: its fix is
reverted, it is reported for a human, `continue` does not retry it, and the queue moves on
**(call)**.

### 3. Where a fix lands

Decided once, when the queue is created, and stored in it.

| What was audited | Where each fix goes |
|---|---|
| code already on the default branch, with a clean tree | its own branch and its own pull request |
| a branch's own changes (the audited commit is not on the default branch) | one commit per bug on that branch, on its existing pull request **(owner)** |
| uncommitted changes | the user is asked once to let the run commit them as their own commit first (on a new branch when they sit on the default branch); then as the row above **(call)** |

Without the commit of the last row, a fix commit would carry the user's unfinished work with it.

**One pull request per bug.** Each branch, `cca/<audit run>/<finding id>`, starts from the commit the
audit read, the original base **(owner)**. Before its pull request opens, the fix is test-merged with
every fix branch of this queue whose pull request is open and with the current default branch, and
tests run on the result **(owner, as proposed)**. The merge is made on a detached HEAD in the same
checkout, whose tree is clean at that point, and the branch is restored afterwards: a separate
worktree would lack the project's installed dependencies, and an editable install would import the
other checkout and pass falsely. The tests are every test file the merged fixes list in L4, plus the
selection each fix run used at Step 5, which `record L5` now stores.

- clean and green: push and open the pull request;
- a conflict only in a `CHANGELOG*` file: resolved there by keeping both sides, and the pull request
  opens **(owner, as proposed)**;
- any other conflict, or a red test: the finding is `waiting`, naming the pull request it waits for.
  Its commit stays on its local branch and the queue moves on;
- the tests cannot run at all: the pull request opens, and its body and the report say the combined
  tests did not run **(call)**. Holding it back would mean one pull request per merge.

**One commit per bug.** The next bug builds on the last fix, so there is no conflict check. Each
commit is pushed when the branch already has an open pull request. If it has none, one pull request
is opened for the branch when the queue ends **(call)**.

**Pushing is new.** `/audit-fix` has never pushed. It pushes and opens a pull request only when `gh`
reports that the user has write permission on the repository; otherwise (a hunt of somebody else's
code, no remote, `gh` absent or signed out) every fix stays a local commit on its branch and the
report says so. A new argument, `no-pr`, asks for that everywhere **(call)**. Nothing is ever
force-pushed.

### 4. The pull request

Title `fix(<scope>): <claim in one line> (<finding id>)`. The body states the bug, the fix, the red
proof (test and the assertion that failed before the fix), the architect's verdict, and any
`Backlog:` lines. It holds one finding, so the body needs no table of others.

### 5. The queue, and continuing it

`queue.json` holds, per finding: `id`, `priority`, `status`, `fix_run`, `branch`, `commit`, `pr`,
`waits_for`, `reason`, `attempts`. Status is one of `pending`, `fixing`, `committed`, `pr_open`,
`waiting`, `parked`, `blocked`, `skipped` (its run was aborted, or the user skipped it), `dropped`
(stale or false positive on re-check). The file also holds the owning session, the Stop hook's
refusal count and a pause. Only the package writes it.

- `python -m cca_checks pipeline queue` prints it and names the next step.
- `pipeline queue skip <id> --reason`, `pipeline queue pause --reason` and `pipeline queue stop
  --reason` are the ways out. Aborting a fix run marks its finding `skipped`, so one bad finding never
  blocks the next.
- A new audit is refused in a checkout whose queue has `pending` findings, and the refusal names
  `continue` and `queue stop`. So at most one queue is unfinished there. `waiting` findings block
  nothing **(call)**.
- The Stop hook holds the session that owns a queue with `pending` findings, with the same three
  refusals as an open run, since the gap between two fix runs is where a run would otherwise be
  dropped **(call)**. An open queue is registered as an open run is, so the hook finds it.
- `/audit-fix continue` fixes what is `pending` or `skipped`, retries what is `parked` once, then
  looks at each `waiting` finding, of any queue in the checkout, whose blocker has merged. It merges the default branch into the waiting
  branch; clean and green opens the pull request. A real conflict starts a fresh fix run from the
  current default branch, with the earlier fix handed to the fixer as a brief.
- It also updates an open pull request of the queue that a merge left conflicting only in
  `CHANGELOG*`. Any other conflict there is reported, not resolved.

The deferred pass is offered once no finding is `pending`.

### 6. The bug ledger

A closed run is captured for the ledger today at `close`, and after 24 hours `bugs record-unlinked`
writes a captured run that no pull request holds as a claimed fix. A `waiting` fix would be recorded
as fixed before it landed, and again when a second run replaced it. So a fix run is captured when its
pull request opens or its commit is pushed to one; a `waiting` run is not captured, and a run that a
fresh one replaced never is. With no pull request at all (`no-pr`, or no write permission) it is
captured at `close`, as today **(call)**.

## What the change touches

- `cca_checks/pipeline_state.py`, `cca_checks/pipeline_cli.py`: the FIX mode, `--queue`, `--finding`,
  `pipeline queue`, the close rules.
- A new module for the queue file and its rules, tested without a repository, as `cca_checks/deferred.py` is.
- `cca_checks/plugin/hooks/cca_gate_core.py` (layers a FIX run owes, the new argument words) and
  `cca_checks/plugin/hooks/cca_stop_guard.py`.
- The prompts: `cca_checks/plugin/commands/audit-fix.md` (Steps 3, 4, 6, 7, the output, Second Pass),
  the Codex skill, and the opencode copy of `/audit-fix`.
- `cca_checks/bugs/pending.py` (when a run is captured), `cca_checks/fixaudit_record.py` (the one
  further cycle in a FIX run) and `cca_checks/plugin/tools/cca_tautology_check.py` (the ledger row of
  a carried finding).
- `README.md`, `docs/configuration.md`, `docs/feature-map.md`, `docs/pipeline-diagram.md`,
  `CHANGELOG.md`.

## Cost

Each bug on STANDARD or DEEP pays for at least one fix audit, one regression review and one
architect pass of its own. The architect and the regression review were shared across the whole
batch before. The audit itself still runs once.

## Checking that it works

Before the first real run, pre-register the prediction and its falsifier. Measures: confirmed fix
audit findings per fix (the stored runs above average about 1.3), the share of fixes the architect
approves the first time, tokens and wall time per fixed bug. The comparison is with past runs, so
it stays observational; a paired comparison on the same confirmed findings would settle it.

## Left to the builder

- Names of functions, and the exact wording of refusals.
- How a FIX run's carried layers are marked in the state file.
- The order in which the pieces land, provided each lands with tests shown red first.
- Whether this document stays in the tree or is retired at merge, by the rule in
  [retired-records.md](../../retired-records.md).

## Note added 2026-12-29: where each branch starts

The owner replaced one rule of section 3 on 2026-12-29. A fix with a pull request of its own no
longer starts from the original base: it starts from the default branch as it is when that fix starts,
fetched first. Starting every fix from the first base wrote later fixes on code that merged fixes had
already changed, and such a fix was built and audited twice. The rest of the section stands. What is
current is in [configuration.md](../../configuration.md), under "The fix queue".

## Note added 2026-12-30: the queue of a deferred run

The same rule replaced the last sentence of section 1 about a deferred run: the bugs of its queue no
longer branch from the audited commit but start as the fixes of any other queue do. Its P3 commit still
starts from the commit that was checked out when the run started. The exceptions to the rule are in
[configuration.md](../../configuration.md), under "The fix queue".
