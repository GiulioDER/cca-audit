# Pre-registration: does a documentation contract help a fresh agent orient in this repo?

Date: 2026-11-28. Status: predicted, not yet measured.

## The question

Does a fresh coding agent, given only this tree, answer more orientation questions correctly, cite
fewer paths that do not exist, and spend fewer turns, once the tree carries the documentation
contract below (arm B) than it does at commit `4313626` (arm A)?

## The intervention (arm B)

Arm B is commit `4313626` plus only the documentation change, rebased onto it, with no change to
any file under `cca_checks/`, `tests/` (other than the new doc check), `pyproject.toml` or
`.github/workflows/`. Code is held equal on purpose, so every answer key stays valid in both arms.
The change is:

1. `AGENTS.md` at the root (read by Codex) and a one-line `CLAUDE.md` that imports it: where things
   live, which documents are live, the gates, and a list of exemplar files to copy.
2. Three kinds of document. **Live** documents are kept true by a CI check. **Evidence**
   (pre-registrations, benchmark results, `docs/reports/`) stays frozen as it already is.
   **Records** (the 28 dated plans and specs under `docs/superpowers/` and `docs/specs/`) retire
   from the tree, by the owner's decision of 2026-11-28: each is deleted, one index file lists it
   with the last commit that held it, and anything in it still true moves into a live document. A
   record stays, with a banner saying it is frozen and may name moved paths, only while code, a
   test or evidence cites it: 4 of the 28 at `4313626`.
3. A feature map: one row per CLI subcommand, claim type, auditor and pipeline layer, naming its
   document and its test. A test lists the real inventory from the code and fails when an item has
   no row. The rows are derived from that inventory, not from the probe questions.
4. A doc check test with a per-file ratchet baseline over the live documents.
5. `CONTRIBUTING.md` and the PR template stop telling agents to take red proof with
   `git stash push -- cca_checks`, which pops other sessions' work when worktrees share a stash.

## What I predict

Primary set (15 questions, `benchmarks/harness/orientation_questions.json`), 5 runs per question per
arm, so n = 75 answers per arm:

| Metric | Arm A | Arm B |
|---|---|---|
| Correct answers | about 80% (60 of 75) | about 90% (67 of 75), a gain of roughly +10 points |
| Answers citing at least one path missing from the tree | about 8% | 3% or less |
| Median turns per answer | about 6 | about 20% fewer |
| Mean cost per answer | baseline | no higher than A |

I expect most of the gain on Q02, Q04 and Q14, where the tree today points at paths that moved,
files generated at install time, or a diagram pinned 232 commits back. I expect the 95% interval on
the difference in correct rate to include zero at this n; the point estimate and the per question
pattern are what I am predicting.

Held-out set (10 questions written by a separate agent from the code alone, not seen by me, stored
outside the repository at `~/.claude/preregistrations/2026-11-28-cca-orientation-heldout.json`,
sha256 `9ab4da8edf89940d6336ba60fa7e13f05a863d330e678fa04130b0561fd188cf`): the same direction as the primary set, with a smaller gain, about +5
points. A gain on the primary set with none on the held-out set means the change taught to the test.

Static checks (the doc check, run on both trees): in arm B, zero broken relative links and zero
backticked paths missing from the tree in live documents, outside an allowlist where each entry
names its reason; every record left in the tree carries the banner, and every retired record is
in the index. Dashes in live prose fall in the files the
change edits; I predict no number for the rest.

## What would falsify this

Any one of these:

- Correct rate in B no higher than in A on the primary set.
- Any primary question where B is correct in at least 2 fewer of its 5 runs than A.
- The held-out set worse in B than in A.
- Answers citing a missing path not lower in B than in A.

## How it will be measured

Runner: `benchmarks/harness/orientation_probe.py --arm <A|B> --tree <clone> --out <runs.jsonl>`.
Each run is one question in a new non-persistent `claude -p` session with `--restricted
--strict-mcp-config --tools Read,Grep,Glob`, model `claude-sonnet-5-5`, budget 0.40 USD per answer.
Each tree is a clone at its commit, with the four probe files removed; the runner refuses a tree
that still holds them, and refuses unless a canary reports no hook output and no MCP tools in the
agent's context.

Scorer: `benchmarks/harness/orientation_score.py <runs.jsonl> --tree A=<clone> --tree B=<clone>`,
and again with `--questions` pointing at the held-out file.

- **Correct rate**: answers whose text contains every `all_of` string of their question, compared
  case-insensitively with backslashes read as slashes, over all answers in the arm. An answer whose
  session ended in error counts as wrong.
- **Stale citation rate**: answers whose SOURCES line names at least one path that is not a tracked
  file or directory of that arm's tree, over all answers in the arm.
- **Median turns** and **mean cost**: `num_turns` and `total_cost_usd` from the session JSON.
- Interval on the difference: Newcombe's method 10, from `benchmarks/harness/interval.py`.

Apparatus checked before this commit: the scorer on a five-row fixture with known answers (a stale
`claude-code/agents` answer scored wrong and stale; an error row scored wrong; a backslash path and
a `:3` suffix read correctly), and the runner refusing a tree that holds the probe files.

Expected cost: 2 arms, 25 questions, 5 runs, 250 answers, at most 100 USD under the per answer cap.

## What I already know

- Memory search on 2026-11-28 (`recall_search`, tenant `cca`) abstained: no earlier decision or
  measurement on documentation style or orientation in this repo.
- An exploratory read of `origin/master` at `4313626` on 2026-11-28, before this record:
  no `CLAUDE.md` or `AGENTS.md` in the tree; 64% of markdown words (110k of 173k) under
  `docs/superpowers/`; more than 30 references to the moved `claude-code/agents/` in 8 dated plans
  and specs; the architecture diagram pinned to `f3f47d8`, 232 commits and 83 changed `cca_checks`
  files behind; 715 em or en dashes in markdown prose across 40 files, live and record mixed. These
  numbers came from a scratch script, not the doc check, and are not the static baseline.
- No probe answer has been run in either arm. The CLI in this session and in the user's terminal
  failed to authenticate on 2026-11-28 (`401 OAuth access token is invalid`), so the canary has not
  run either.

## Confounds I can name now

- **Two changes at once.** Arm B both adds guidance and removes most of the prose an agent can
  land in. The probe cannot say which of the two helped; it tests the package.

- **Teaching to the test.** I wrote the primary questions after reading the tree and knowing its
  traps, and I will write arm B. The held-out set is the control; the feature map is derived from
  the code inventory.
- **The user's global `~/.claude/CLAUDE.md` likely loads in both arms** (canary item B). It is the
  same in both and is what a real next agent on this machine reads, but it mentions this project.
- **Model nondeterminism and version.** Both arms run with the same model id in the same week; a
  model change between arms voids the comparison.
- **Clustered answers.** Five runs of one question are not independent, so the Newcombe interval is
  narrower than the truth. The per question table is reported alongside it.
- **Substring keys.** An answer that lists many paths can contain a key by accident. Q01 to Q15
  keys are full paths or exact identifiers to keep this rare; a scan of wrong and right answers for
  this is part of the result.

## Static baseline, arm A (2026-11-28)

**Status:** arm A static measured; probe not yet run in either arm.

`python -B scripts/check_docs.py --root <clone at 4313626>`, with `scripts/check_docs.py` as of the
commit that adds this section. Its allowlist of five path prefixes was written before this run,
informed by the exploratory scan above.

| Metric | Arm A |
|---|---|
| Live documents | 39 |
| Broken relative links in live documents | 0 |
| Repository paths in live documents not in the tree | 4 |
| Dashes in live prose | 307, in 24 of 39 files |
| Records without the banner | 32 of 32 (28 plans and specs, 3 articles, `CHANGELOG.md`) |

The 4 paths: two examples in `docs/configuration.md` (one names a file of another project), and two
paths written relative to a package directory (`docs/extending.md`, `docs/local-auditor-memory.md`).
The checker's red proof is in the docstring of `tests/test_check_docs.py`.

## Deviation before any probe answer (2026-11-28)

The predictions above are unchanged. The provider is not: the stored Claude Code login on this
machine is expired and the owner has no Anthropic API key, so both arms run through OpenRouter's
Anthropic-compatible endpoint (`ANTHROPIC_BASE_URL=https://openrouter.ai/api`, the OpenRouter key
in `ANTHROPIC_AUTH_TOKEN`, set by the owner) with `--model anthropic/claude-sonnet-5.5`, OpenRouter's
slug for the same model. The runner logs the base URL in each arm's canary row; a run whose canary
row shows a different endpoint from the other arm's is void.

Two consequences, stated before measuring. `--max-budget-usd` relies on Claude Code's own price
table, which may not price an OpenRouter slug, so the hard cost cap is a credit limit on the
OpenRouter key (100 USD for both arms), not the per answer flag. And `total_cost_usd` may then
read zero or be wrong, so mean cost is reported from OpenRouter's usage page per arm, not from the
session JSON, if the two disagree.

## Second deviation before any probe answer (2026-11-28)

The predictions above are unchanged. The model is not: on the owner's request to cut cost, both arms
run `--model anthropic/claude-haiku-5.5` instead of `anthropic/claude-sonnet-5.5`. OpenRouter lists
it at 0.10 and 0.50 USD per million input and output tokens against 2.00 and 10.00 for Sonnet 5.5,
read on 2026-11-28 from openrouter.ai/anthropic/claude-haiku-5.5. The credit limit on the key for
both arms becomes 10 USD.

What this changes, stated before measuring: a weaker model is the agent most likely to lean on the
documentation, so an effect may be larger here than for the stronger models that usually work in
this repo, and a result on Haiku says nothing about them. The predicted numbers were made for
Sonnet and are kept as written; the gap will be read with this in mind.

## Result, arm A (2026-11-28)

**Status:** arm A measured; arm B not built.

Both runs: `anthropic/claude-haiku-5.5` through `https://openrouter.ai/api`, canary
`A=no B=no C=no`, no session errors. Held-out file sha256 checked against the value above before
scoring. Scored with `benchmarks/harness/orientation_score.py` as committed.

| Metric | Predicted, arm A | Measured, primary (n = 75) | Measured, held-out (n = 50) |
|---|---|---|---|
| Correct answers | about 80% | 73/75, 97% (95% CI 91% to 99%) | 50/50, 100% (95% CI 93% to 100%) |
| Answers citing a missing path | about 8% | 0/75 | 0/50 |
| Median turns | about 6 | 4 | 4 |
| Cost, session JSON | | 0.079 USD | 0.051 USD |

**Gap.** Correct rate was 17 points above the prediction on the primary set, and the stale
citation rate 8 points below it. I predicted that the stale records would mislead a fresh agent on
Q02, Q04 and Q14; each was correct in 5 of 5 runs, so on direct "where is X" questions this agent
reads the code and is not misled by the dated plans. That belief was wrong.

The 2 misses were both Q11, and both named `tests/test_fixaudit_prose.py`, which also checks the
`audit-fix.md` contract table. The question had two defensible answers; that is a defect of the
question, left unscored as written.

**Consequence for the comparison.** With arm A at 97% and 100%, arm B can gain at most 3 points on
the primary set and none on the held-out set, so the predicted +10 and +5 cannot occur, and the
correct rate cannot test the claim. The stale citation rate cannot fall below zero. Of the
registered metrics, only turns and cost can still move. The probe as designed measures lookup,
which this repository's code already answers; it does not measure what documentation adds.

## Note on the first deviation (2026-11-29)

The first deviation above says why the provider changed: on 2026-11-28 the Claude Code login
stored on the machine that ran the probe had expired, and no Anthropic API key was available to
the probe. That describes the setup on that day and is recorded only because it explains the
switch to OpenRouter. It says nothing about the project's current access, and it is left as
written because this record is frozen.

## Arm B as run, before any arm B answer (2026-11-29)

The predictions above are unchanged. Arm B is commit `9c42f89`, the tree measured as arm B of the
task probe (`docs/preregistrations/2026-11-28-task-probe.md`, section "Arm B as built"), which
lists where it falls short of the intervention defined here: the retired records were not audited
for statements still true, and `docs/v3-design.md` keeps its dashes. It does not hold the later
rewording of the red proof rule, which no question here asks about. It was built after arm A of this
probe was scored; I had read arm A's primary answers (the Q11 misses) and never the held-out
questions. The feature map was derived from the code's inventory, as registered.

The clone is at `9c42f89` with no uncommitted change and none of this probe's files. The runner and
scorer are those of arm A, unchanged except that the tool list became a default argument; the
command line an answer runs with is identical. Model and endpoint are arm A's:
`anthropic/claude-haiku-5.5` through `https://openrouter.ai/api`, budget 0.40 USD per answer.

What this run can show, stated now because arm A is at ceiling (73/75 and 50/50): not a gain in
correct rate, which has at most 2 answers of room. It can show a loss, which is what the
falsifiers about a question correct in at least 2 fewer runs, and about the held-out set, are for:
whether retiring 24 records and adding `AGENTS.md` and the feature map made lookup worse. It can
also move turns, cost and stale citations.

## Result, arm B, and the verdict (2026-11-29)

**Status:** measured, both arms, both sets.

Both runs: `9c42f89`, `anthropic/claude-haiku-5.5` through `https://openrouter.ai/api`, canary
`A=no B=no C=no`, no session errors. Held-out file sha256 checked against the value above before
scoring. Scored with `benchmarks/harness/orientation_score.py` against a clone of each arm.

| Metric | Predicted, B | A, primary | B, primary | A, held-out | B, held-out |
|---|---|---|---|---|---|
| Correct answers | about 90% | 73/75 | 75/75 (95% CI 95% to 100%) | 50/50 | 50/50 |
| B minus A, correct rate | about +10 points | | 95% CI -3% to +9% | | 95% CI -7% to +7% |
| Answers citing a missing path | 3% or less | 0/75 | 0/75 | 0/50 | 0/50 |
| Median turns | about 20% fewer than A | 4 | 4 | 4 | 4 |
| Cost, session JSON | no higher than A | 0.079 USD | 0.088 USD | 0.051 USD | 0.055 USD |

Per question, every primary question was 5/5 in B; in A all were 5/5 except Q11 (3/5). Every
held-out question was 5/5 in both arms.

**Against the falsifiers.**

- Correct rate in B no higher than in A, primary: not met, B is 2 answers higher. Both are Q11,
  which this record already called a question with two defensible answers, so I read it as noise
  in a defective question, not as a gain.
- A primary question correct in at least 2 fewer runs in B: not met; none lost a run.
- The held-out set worse in B: not met; 50/50 in both.
- Answers citing a missing path not lower in B than in A: **met**, as registered. Both arms are at
  0, so B cannot be lower. By the rule as written the claim is falsified on this criterion. What
  it means is that arm A was already at the floor: the stale records did not mislead this agent
  into citing a path that is gone, so there was nothing for the contract to remove.

**Gap.** I predicted a lookup gain of about 10 points, fewer stale citations, fewer turns, and no
added cost. Measured: no gain the probe can show, no stale citations in either arm, the same
median turns, and a cost about 8% to 11% higher in B (about 0.013 USD over both sets). The belief
that was wrong is the one recorded under arm A: on "where is X" questions this agent reads the code
and is not misled by dated plans. What the contract did not do is harm lookup; retiring 24 records
cost no answer. Answers cited the new documents rarely: the feature map in 3 of 125, `AGENTS.md`
in 2 of 125.

Where the contract did measurably help is in the agents' changes, not their lookups: see the task
probe (`2026-11-28-task-probe.md`), whose falsifiers were not met.
