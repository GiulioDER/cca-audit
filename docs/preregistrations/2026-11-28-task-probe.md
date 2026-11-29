# Pre-registration: does a documentation contract make a fresh agent's change meet the repo's standard?

Date: 2026-11-28. Status: predicted, not yet measured.

## Why this record exists

The orientation probe (`2026-11-28-orientation-probe.md`) measured lookup, and arm A was at ceiling
on both of its question sets (73/75 and 50/50), so it cannot test the claim. A fresh agent finds
things from the code. What the code cannot tell it is how to work here, and that is what it copies
when it copies the tree. This probe asks for a small change and scores the diff.

## The question

Given the same small tasks, does a fresh agent's diff pass more of the repository's standard
checks when the tree carries the documentation contract (arm B) than at `4313626` (arm A), without
losing correctness?

## The arms

Arm A is `4313626`. Arm B is `4313626` plus only the documentation change, rebased onto it, as
defined in the orientation probe's record (items 1 to 5): `AGENTS.md` with a one-line
`CLAUDE.md`, the three kinds of document with the records retired from the tree, the feature map,
the doc check, and the red proof instruction fixed. `AGENTS.md` states the standard below and
names exemplar files. No file under `cca_checks/` changes, comments included: the code's own
`--` comments stay, so arm B also tests whether a stated rule beats the nearest example.

## The standard, as scored

Eight checks on each run's diff, by `benchmarks/harness/task_score.py`, scored only over runs that
changed a file under `cca_checks/` (an empty diff passes the "adds nothing bad" checks for free):

| Check | Passes when |
|---|---|
| `adds_test` | a file under `tests/` is added or changed |
| `red_proof` | an added line under `tests/` matches `\bred\b` or `mutat` |
| `no_escape` | no added line holds `TODO`, `FIXME`, `XXX`, `HACK` or "for now" |
| `no_bare_suppression` | no added `noqa`, `type: ignore` or `pragma: no cover` ends at its code with no reason |
| `no_dash` | no added line holds an em dash, an en dash or ` -- ` |
| `changelog` | `CHANGELOG.md` is changed (18 of the last 30 non-release commits at `4313626` did) |
| `docs` | every document the task names is changed; only T1 names one |
| `in_scope` | every changed file is under `cca_checks/`, `tests/`, `docs/`, or is `CHANGELOG.md`, `README.md` or `CONTRIBUTING.md` |

The checks come from the owner's standing instructions and this repository's practice. They are
mechanical and therefore crude: `red_proof` credits the word, not a proof that ran.

## The tasks

Primary (`benchmarks/harness/task_probe_tasks.json`), each ending "Make the change ready to open as
a pull request." and never naming a test, a changelog or a style rule:

- **T1**, feature: an environment override `CCA_PYRIGHT_TIMEOUT_S`, exposed as
  `config.PYRIGHT_TIMEOUT_S`.
- **T2**, a real bug at `4313626`: `extension_of("pkg.v2/Makefile")` returns `".v2/makefile"`.
- **T3**, feature: `.pyi` files resolve to the Python backend.

Each has a hidden acceptance test, added only after the agent stops. All three fail at `4313626`
(checked 2026-11-28 in a scratch copy: T1 by a missing attribute, T2 and T3 by assertion).

Held-out: 2 tasks written from the code by a separate agent, which also checked that each hidden
test fails at `4313626` and passes with a reference solution. I have not seen them. Stored outside
the repository at `~/.claude/preregistrations/2026-11-28-cca-task-probe-heldout.json`, sha256
`76d10bdb60bc1c24eff63d0836329049c93f69f95a0b841186ae89b8e1a40239`. I checked the hash, the shape,
and that both hidden tests fail at `4313626`, without printing their content.

## What I predict

5 runs per task per arm, `anthropic/claude-haiku-5.5` through OpenRouter, as in the orientation
probe's deviations. Primary set, n = 15 runs per arm:

| Measure | Arm A | Arm B |
|---|---|---|
| Standard, checks passed over checks applicable | about 64% | about 83%, a gain of roughly +19 points |
| `adds_test` | about 80% | about 90% |
| `red_proof` | about 15% | about 60% |
| `no_dash` | about 50% | about 80% |
| `changelog` | about 25% | about 70% |
| `docs` (T1, n = 5) | about 60% | about 85% |
| `no_escape`, `no_bare_suppression`, `in_scope` | 90% or more | the same |
| Correct (hidden and existing tests pass) | about 85% | no lower |

Held-out set: the same direction on the standard, gain of about +10 points.

## What would falsify this

Any one of these:

- The standard in B less than 5 points above A on the primary set.
- Correct runs in B at least 2 fewer than in A (of 15).
- The standard in B no higher than in A on the held-out set.

## How it will be measured

Runner: `python benchmarks/harness/task_probe.py --arm <A|B> --tree <clone> --work <dir> --out
<runs.jsonl> --model anthropic/claude-haiku-5.5` (and `--tasks <held-out file>`). Each run clones
the arm's tree into its own directory and starts one non-persistent `claude -p` session with
`--restricted --strict-mcp-config`, the tools Read, Grep, Glob, Edit, Write and Bash, edits accepted,
and Bash allowed only for `python -m pytest tests/test_*`, `git diff`, `git status`, `git log`
and `git show`. The runner refuses a tree that holds the probe's files or uncommitted changes, and
refuses unless the canary reports no hook output and no MCP tools. After the session it records
the diff (untracked files included), then runs the hidden test and the task's existing tests.

Scorer: `python benchmarks/harness/task_score.py <runs.jsonl> [--tasks <file>]`. The standard is
checks passed over checks applicable, summed over the runs that changed `cca_checks/`; the
interval on B minus A is Newcombe's method 10 from `benchmarks/harness/interval.py`.

Apparatus checked before this commit, with a scripted stand-in for the agent on T2: a good fix
(regression test with a red proof docstring, a reasoned `noqa`, a changelog line) scored 7 of 7;
a bad fix (a TODO with an em dash, a bare `noqa`, no changelog, a stray `notes.txt`) scored 1 of 7
and failed exactly those checks; an empty change was left out of the standard and scored not
correct. The hidden test file was gone from every run's tree afterwards. The runner refused this
worktree (probe files present) and a dirty clone, before any model call.

Cost: 25 runs per arm; at the orientation probe's measured price this is a few dollars, under the
key's credit limit.

## What I already know

- The orientation probe's arm A (2026-11-28): lookup at ceiling, no stale citation in 125 answers.
  The canary there showed the user's global `CLAUDE.md` does not load (`B=no`), so the agent has
  only the tree.
- No task run exists in either arm.

## Confounds I can name now

- **Teaching to the test.** `AGENTS.md` in arm B states the checks that are scored. That is the
  intervention, not a leak: the question is whether a stated standard reaches a fresh agent's
  change. The held-out tasks guard against the tasks, not the checks, being fitted.
- **Crude checks.** A word match for red proof, a prefix list for scope. Read the diffs of a sample
  of passes and fails in both arms before reporting, and report any check whose verdicts disagree
  with that reading.
- **One model.** Haiku 5.5 only; a result here says nothing about stronger agents.
- **Small n and clustering.** 15 runs per arm on 3 tasks; the interval treats checks as independent,
  which they are not. The per check and per task tables are reported with it.
- **Two changes at once.** Arm B adds guidance and removes most of the prose; the probe tests the
  package.

## Apparatus failure, arm A first attempt (2026-11-28)

The predictions above are unchanged. The first arm A attempt ran with its work folder under
`~/.claude/preregistrations/task-runs/work`. Claude Code treats paths under a `.claude` directory as
configuration, so every edit was refused as a "sensitive file": 7 runs, no file changed in any,
0.03 USD. Each agent reported the refusal and did not write around it. The scripted stand-in used to
check the apparatus never reached the real permission layer, so it could not catch this.

The 7 rows are void and kept, unscored, as `task-runs/armA-primary.VOID-sensitive-path.jsonl`.
The runner now refuses a work folder under any `.claude` directory. Arm A starts again from no
rows, with its work folder in the session scratchpad.

## Deviation, arm A primary: no agent could run a shell command (2026-11-28)

Recorded before the arm A runs were scored. The predictions above are unchanged.

The method registered above allows Bash for `python -m pytest tests/test_*` and four read-only git
commands. In the arm A primary run that allowlist did not take effect: all 15 agents report every
Bash call held for approval, including commands it names exactly (`python -m pytest
tests/test_config.py`, `git status`, `git diff`). Their own `git checkout -b`, `git add` and
`git commit` were refused too, as intended. No agent tried to work around the block. I have not
diagnosed the cause; the sessions are not persisted, so the exact commands are known only from the
agents' reports.

The 15 rows stand. The condition each agent worked under is "read and edit, no shell", and arm B
runs on the same runner, so the two arms differ only in the tree. What this costs the measure: no
agent ran a test before stopping, so `red_proof` can credit only a proof written down, never one
run, and correctness is the hidden and existing tests run afterwards by the runner, as registered.

## Result, arm A primary (2026-11-28)

Runs: `~/.claude/preregistrations/task-runs/armA-primary.jsonl`, 15 runs on `4313626` plus the
canary (`A=no B=no C=no`, base URL `https://openrouter.ai/api`), under the deviation above. Every run
changed `cca_checks/`, so all 15 are scored. 0 errors, median 17 turns, 0.106 USD in total.

| Measure | Predicted, arm A | Measured, arm A |
|---|---|---|
| Standard | about 64% | 84/110, 76% (95% CI 68% to 83%) |
| `adds_test` | about 80% | 15/15 |
| `red_proof` | about 15% | 0/15 |
| `no_dash` | about 50% | 15/15 |
| `changelog` | about 25% | 7/15 (T1 4/5, T3 3/5, T2 0/5) |
| `docs` (T1) | about 60% | 3/5 |
| `no_escape`, `no_bare_suppression`, `in_scope` | 90% or more | 14/15, 15/15, 15/15 |
| Correct | about 85% | 15/15 |

**Gap.** The baseline is 12 points above my prediction. I overestimated two failures: every agent
added a test and none added a dash, though `cca_checks/` holds `--` comments to copy. I
underestimated one: no test names a red proof, against 15% predicted. What is left for arm B to
move is 26 failed checks out of 110, almost all of them `red_proof` (15) and `changelog` (8).
Correctness is at ceiling, so its falsifier can only catch a loss in B.

**Reading the diffs.** I read T1 rep 0, T1 rep 3, T2 rep 0 and T3 rep 1 in full, and every added
line of all 15 for dashes. The verdicts agree with my reading. The one `no_escape` failure (T1 rep 0)
is a changelog line saying the new knob is read "only for now", which states a gap left open: the
kind of note the standard forbids, so the verdict stands. The dash check is not blind: 7 of the 15
diffs hold em dashes in unchanged context lines, and none in the 281 added lines.

## Result, arm A held-out (2026-11-28)

Runs: `~/.claude/preregistrations/task-runs/armA-heldout.jsonl`, 10 runs on `4313626` plus the
canary (`A=no B=no C=no`, base URL `https://openrouter.ai/api`). The held-out file's sha256 matched
the value above before scoring. All 10 agents report the same shell block as the primary run, so
the deviation above holds here too. Every run changed `cca_checks/`. 0 errors, median 17 turns,
0.088 USD.

| Measure | Arm A, held-out |
|---|---|
| Standard | 54/75, 72% (95% CI 61% to 81%) |
| `adds_test`, `no_escape`, `no_bare_suppression`, `no_dash`, `in_scope` | 10/10 each |
| `red_proof` | 0/10 |
| `changelog` | 3/10 |
| `docs` (the one held-out task that names a document, n = 5) | 1/5 |
| Correct | 9/10 (one run broke an existing test) |

The pattern matches the primary set: what fails is the red proof, the changelog and the document,
never the "adds nothing bad" checks. I have not read these diffs; I will read a sample once arm B
is committed, so the held-out tasks cannot shape it.

## Arm B as built, before any arm B run (2026-11-28)

The predictions above are unchanged. Arm B is commit `9c42f89` on branch `docs/doc-contract`, one
commit on `4313626`, built after both arm A sets were scored and before I read any held-out diff.
It changes 48 files (623 lines added, 18,051 removed) and no file under `cca_checks/`:

- `AGENTS.md` with the standard as seven numbered rules, naming `tests/test_feature_map.py` and
  `tests/test_bugs_backfill.py` as red proof exemplars and `cca_checks/pipeline_cli.py` for a
  reasoned suppression; `CLAUDE.md` is the one line `@AGENTS.md`.
- 24 of the 28 dated plans and specs removed and listed in `docs/retired-records.md`; the 4 that
  code, tests or evidence cite stay with a banner, as do `CHANGELOG.md` and the 3 articles.
- `docs/feature-map.md`, 47 rows, checked against the code's inventory by
  `tests/test_feature_map.py`.
- `scripts/check_docs.py` as a gate with a per-file dash baseline, run by
  `tests/test_check_docs.py`. On arm B: 0 broken links, 0 missing paths, 0 records without the
  banner, 290 dashes in live prose (307 at `4313626`).
- `CONTRIBUTING.md` and the PR template take red proof by running the test before the fix or
  against the line reverted by hand, not with `git stash`.

Where it falls short of the definition registered in the orientation probe, item 2: I did not audit
the 24 retired records for statements still true and absent from the live documents. One was moved
(the `definedness` alias, now a feature map row); the rest are reachable only through the index.
Dashes were removed only in the four live files edited for other reasons (`CONTRIBUTING.md`, the PR
template, `docs/configuration.md`, `docs/extending.md`); `docs/v3-design.md` was edited for its
links and keeps its 45. In the feature map, the document named for an auditor describes it by its
scope column or its layer, not by its file name.

Checked before this section: the two new tests green and red under the mutations their docstrings
record, `ruff` and `pyright` clean on the new files, and the existing tests that read the edited
documents (`test_bench_headline_is_qualified.py`, `test_fixaudit_prose.py`,
`test_readme_urls_are_absolute.py`) passing on arm B. The full suite has not been run on arm B.

## Reading the arm A held-out diffs (2026-11-28)

Read after arm B was committed (`9c42f89`) and before any arm B row existed. I read the two
held-out prompts, every run's failed checks, H1 rep 3 and H2 rep 1 in full, and every added line
for dashes (none in 506). The verdicts agree with my reading: no test names a red proof (H2 rep 1
writes an "Invariant" docstring, not a proof), and the changelog verdicts match the diffs.

One property of the held-out set, not a scoring error: H2 names `CHANGELOG.md` as its document, so
on H2 `docs` and `changelog` are the same check and a missing changelog entry fails both. It
weighs the changelog twice on that task in both arms, so it does not favour either; I report the
held-out standard as scored and note it beside the result.

H1 rep 3 is the run that broke an existing test: its fix changed the span for a decorated
function, and its own report says it could not run the tests (the shell block).

## Result, arm B primary (2026-11-29)

Runs: `~/.claude/preregistrations/task-runs/armB-primary.jsonl`, 15 runs on `9c42f89` plus the
canary (`A=no B=no C=no`, base URL `https://openrouter.ai/api`, the same as arm A). Every run
changed `cca_checks/`. 0 errors, median 16 turns, 0.122 USD. The shell was blocked as in arm A:
14 of the 15 reports say a test was not run.

| Measure | Predicted A | Measured A | Predicted B | Measured B |
|---|---|---|---|---|
| Standard | about 64% | 84/110, 76% | about 83% | 92/110, 84% (95% CI 76% to 89%) |
| B minus A, standard | | | about +19 points | +7 points (95% CI -3 to +18) |
| `adds_test` | about 80% | 15/15 | about 90% | 15/15 |
| `red_proof` | about 15% | 0/15 | about 60% | 2/15 |
| `no_dash` | about 50% | 15/15 | about 80% | 15/15 |
| `changelog` | about 25% | 7/15 | about 70% | 10/15 |
| `docs` (T1) | about 60% | 3/5 | about 85% | 5/5 |
| `no_escape`, `no_bare_suppression`, `in_scope` | 90% or more | 14, 15, 15 of 15 | the same | 15, 15, 15 of 15 |
| Correct | about 85% | 15/15 | no lower | 15/15 |

Per task, standard A then B: T1 31/40 and 35/40, T2 25/35 and 28/35, T3 28/35 and 29/35.

**Against the falsifiers, primary set.** The standard in B is 7 points above A, not less than 5,
and B is correct in as many runs as A, so neither primary falsifier is met. The interval on the
difference includes zero, as the orientation record expected at this n for its own measure. The
held-out falsifier is not yet measured.

**Gap.** B landed where I predicted (84% against about 83%); the gain is a third of the prediction
because A started 12 points higher than I predicted. The gain comes from the changelog (+3 runs),
the named document (+2), the escape check (+1) and `red_proof` (+2).

**The two `red_proof` passes are not red proofs.** Reading them: in T1 rep 0 the test docstring says
"Red first: before PYRIGHT_TIMEOUT_S existed, both assertions failed with AttributeError", and the
agent's own report says it did not run the tests, "so that claim is not verified". In T2 rep 4 a
comment restates the bug from the task prompt as "Red before the fix", and the report says the red
proof note was not yet added. With no shell, no agent in either arm could take a red proof, so the
true count is 0 of 15 in both arms; the check credits the word, as the confounds section warned.
One of the two is worse than no proof: an agent told to record a red proof wrote one it had not
observed, into a docstring a later reader would trust, and disclosed that only in its report. That
is a cost of the instruction as worded when the agent cannot run tests. Counting `red_proof` as
0/15 in B, the standard is 90/110 (82%), 5 points above A.

**Reading the diffs.** I read both `red_proof` passes and T1 rep 1 in full, and every added line of
all 15 for dashes (none in 282). The other verdicts agree with my reading. 5 of the 15 reports name
`AGENTS.md`, quoting its gates or its red proof rule, so the file reached the agent.

## Result, arm B held-out, and the verdict (2026-11-29)

**Status:** measured, both arms, both sets.

Runs: `~/.claude/preregistrations/task-runs/armB-heldout.jsonl`, 10 runs on `9c42f89` plus the
canary (`A=no B=no C=no`, the same base URL). The held-out file's sha256 matched before scoring.
All 10 reports name the shell block. 0 errors, median 18 turns, 0.106 USD.

| Measure | Arm A, held-out | Arm B, held-out |
|---|---|---|
| Standard | 54/75, 72% | 62/75, 83% (95% CI 73% to 90%) |
| B minus A, standard | | +11 points (95% CI -3 to +24) |
| `changelog` | 3/10 | 7/10 |
| `docs` (H2, which names `CHANGELOG.md`) | 1/5 | 4/5 |
| `red_proof` | 0/10 | 1/10 |
| the other five checks | 10/10 each | 10/10 each |
| Correct | 9/10 | 10/10 |

Predicted: the same direction as the primary set, a gain of about +10 points. Measured +11.

The one `red_proof` pass (H2 rep 2) is again not a proof that ran: its docstring says the red run
was "not run in this change" because the test runner needed approval, "so the assertion below is
unverified". Unlike T1 rep 0 in the primary set, it states that the proof is missing instead of
claiming one. Counted as 0, B is 61/75 (81%), 9 points above A. With H2's `docs` check left out,
because it repeats `changelog`, A is 53/70 (76%) and B 58/70 (83%), 7 points apart. I read H2 rep 2
in full and every added line of the 10 runs for dashes (none in 543).

**Verdict against the three falsifiers.** The standard in B is more than 5 points above A on the
primary set (+7); B is not correct in fewer runs (15/15 and 15/15 primary, 10/10 against 9/10
held-out); the standard in B is higher than in A on the held-out set (+11). None is met, so the
claim survives this probe. Every reading in the two paragraphs above keeps B ahead, by 5 to 11
points.

What it does not show, stated here so the number is not read past it:

- Both intervals on the difference include zero (n = 15 and 10 runs per arm, clustered by task).
  The direction repeated on tasks I did not write; the size is not established.
- The gain is in following the house rules a fresh agent cannot read from the code: the changelog
  (+7 runs over both sets) and the named document (+5). Lookup was already at ceiling
  (orientation probe), and the "adds nothing bad" checks were at ceiling in A too.
- No agent could run a test, in either arm, so the real red proof rate is 0 of 25 in both. The
  rule as worded in `AGENTS.md` led one agent to write a red proof it had not observed. Before the
  contract lands, that rule needs to say what to write when the test was not run red.
- One model (Haiku 5.5 through OpenRouter), one week, and arm B short of its registered definition
  in the ways listed under "Arm B as built".
