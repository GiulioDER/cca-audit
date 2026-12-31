# Pre-registration: does the prior-bugs brief add confirmed L1 findings, by random holdout

**Date:** 2026-10-31   **Status:** predicted, not yet measured

## The question

In live CCA DIFF runs at STANDARD or DEEP, is the mean number of confirmed L1 findings per run
higher in runs whose auditors get the prior-bugs brief than in runs assigned to the holdout, and
by how much?

Secondary: what share of confirmed L1 findings in brief runs cite a memory record, and do cited
findings confirm at least as often as uncited ones?

## What I predict

1. **Gap, brief arm minus holdout arm, confirmed L1 findings per run: about +1.0** (rough range 0
   to +2). The brief arm is unlikely to lose findings, because the auditor text now says a
   record never raises or lowers the bar; and it is unlikely to gain much, because the brief
   lists at most a handful of records near the change.
2. **At the first look the 95% interval for the gap includes 0.** With a per-run standard
   deviation near 4.8 (measured below) and 15 holdout runs against about 30 brief runs, the
   standard error of the gap is about 1.5, so only a gap above about 3 would be detected. I
   expect "inconclusive", and I am writing that down so it reads as the expected outcome, not as
   a disappointment.
3. **Citation share:** between 10% and 30% of confirmed L1 findings in brief arm runs have a
   non-empty `memory_ids`.
4. **Cited findings confirm at least as often as uncited ones** (L2.5 CONFIRMED over CONFIRMED
   plus FALSE_POSITIVE, brief arm runs).
5. **Unlisted citations** (ids the brief did not print) are under 10% of cited ids.

## What would falsify this

- Prediction 1: a point estimate of the gap at or below 0, or above +3.
- Prediction 2: an interval that excludes 0 at the first look (either direction).
- Prediction 3: a share below 0.10 or above 0.30.
- Prediction 4: cited precision below uncited precision by more than 0.05.
- Prediction 5: unlisted at or above 10% of cited ids.

A claim that the brief **adds** findings needs the interval's lower bound above 0. Nothing in this
record licenses that claim from a positive point estimate alone.

## How it will be measured

**Assignment.** A DIFF run is in the holdout arm when `int(sha256(run_id), 16) % 3 == 0`
(`cca_checks/bugs/holdout.py`), recorded in each run's `memory-arm.json` and `summary.json`
`memory_arm`. Holdout runs render the brief as the empty no-match form; auditors are not told.

**Window.** Opens at the first run after both installs are in place: CCA from the merge commit of
this build (`~/.claude` and Codex), and RE-call's auditor-brief hook with the holdout skip
(GiulioDER/RE-call branch `claude/cca-holdout-skip`) deployed to `~/.claude/hooks/recall_hooks`
and used by the Codex bridge. A run before either install is out. Both timestamps are recorded in
the result.

**Runs.** `python benchmarks/harness/memory_gap.py --root ~/Documents --since <window start>` and
the same with `--root ~/.codex/worktrees`, rows merged by `run_id` (first seen kept). In: closed
DIFF runs at STANDARD or DEEP with a readable arm. Out, counted by reason: HUNT, deferred, FAST,
untimed, no verdicts, unreadable, no arm. Runs are analysed by **assigned** arm: a brief arm run
whose brief happened to be empty stays in the brief arm.

**Metric names.**
- **confirmed per run**: L1-prefixed findings with a CONFIRMED verdict in the run's own stored
  L2.5, over included runs (a run with no L1 finding counts 0), per arm.
- **gap**: brief arm mean minus holdout arm mean; **interval**: Welch 95% interval of that
  difference from the per-run counts.
- **citation share**: over brief arm runs, confirmed L1 findings with a non-empty `memory_ids`
  (`memory_attribution.by_verdict.CONFIRMED`) over all confirmed L1 findings in those runs.
- **cited precision**: `by_verdict.CONFIRMED / (CONFIRMED + FALSE_POSITIVE)`; uncited precision from
  the run's L2.5 rows minus the cited ones.
- **unlisted share**: sum of `memory_attribution.unlisted` over sum of distinct cited ids.

**Looks.** One look when the holdout arm has **15** included runs, with every included brief arm
run in the same window. If the interval includes 0, one further fixed look at **30** holdout runs.
No other looks. The holdout stays on (`holdout.ACTIVE`) until the last look, then a PR turns it
off.

## What I already know

- 2026-10-31, `memory_gap.py` over the PR 104 window (2026-10-28T20:01:05Z to
  2026-10-31T11:06:21Z, both roots): 24 included runs, **all** with a non-empty brief, mean
  **5.708** confirmed per run, standard deviation **4.80**, median 4.5. That is the brief arm's
  likely scale and spread; there was no no-brief run to compare, which is why this record uses a
  holdout (design revision of 2026-10-31).
- `docs/preregistrations/2026-10-20-prior-bugs-in-brief.md` and
  `2026-10-20-prior-bugs-rule-and-noise.md`: in replays, the brief with its old suppression rule
  gave fewer confirmed findings, and the deficit was the same size as run-to-run noise (one arm
  moved by up to 6 between identical runs). The rule sentence, not the history, carried it.
- `recall_search` on the cca tenant for a live brief versus no brief measurement abstained
  (corpus gap) on 2026-10-31.

## Confounds I can name now

- **Diff mix.** Runs differ in size and kind; randomisation balances this only in expectation,
  and 15 holdout runs is small. In the PR 104 window ten descending PR range audits produced 57
  confirmed findings and no false positive, so a few such runs landing in one arm can move the
  gap by more than the effect.
- **Leakage outside the brief.** Codex auditors also get a block from RE-call's SubagentStart
  hook; the holdout skip there is required, and runs before it is deployed are out. In the hosted
  path the orchestrator still sees the records, and run directory files (`prior-records.json`,
  `memory-arm.json`) are readable by an auditor that looks.
- **fp-check is the judge, not ground truth.** CONFIRMED is the L2.5 verdict.
- **Assignment by run id.** Run ids are chosen by the orchestrator (stamps or names); the hash
  makes the arm unpredictable without computing it, but a second run of the same id lands in the
  same arm.
- **Model mix.** Auditors inherit the session model; a change of model inside the window moves
  every number in both arms.
- **Citation inflation.** The auditor text asks auditors to check each record's bug class, so a
  finding near a record has a ready "led to" claim. Prediction 3 and 4 are about attribution as
  reported, not about causation.

## Deviation (2026-12-05), appended before the first look; the text above is unchanged

**The registered roots no longer hold every run.** "How it will be measured" reads runs from
`--root ~/Documents` and `--root ~/.codex/worktrees`. When this record was written every CCA
checkout on the maintainer's machine sat under one of those two roots. From 2026-11-23 the
maintainer moved checkouts to a second drive (`F:`); most now sit there behind a junction at the
old path, which `memory_gap.runs` walks, but RE-call's newer worktrees live in a separate clone at
`F:/Work/recall`, and a few runs live under `~/.claude` and `F:/Worktrees`, with no path into them
from either registered root.

Measured 2026-12-05 over the window `--since 2026-11-04T12:58:53Z`, counting runs per assigned arm
only (no confirmed count, false positive count or other outcome was read by arm):

| Roots | Included holdout runs | Included brief runs |
|---|---|---|
| the two registered roots | 3 | 16 |
| the five roots below | 13 | 38 |

A walk of every directory on both drives found no in-window run the five roots miss. In the same
check every included run's recorded arm equalled its hash, and no holdout run's summary showed a
non-empty brief.

**Change.** Every look reads the five roots, in this order, rows merged by `run_id` with the first
seen kept, as before:

    python benchmarks/harness/memory_gap.py --root ~/Documents --root ~/.codex/worktrees \
        --root ~/.claude --root F:/Work --root F:/Worktrees --since 2026-11-04T12:58:53Z

Nothing else changes: the arms, the metrics, the window, the exclusions and the looks at 15 and 30
holdout runs stand as registered. The change was decided from arm counts alone, so it cannot have
been chosen for its effect on the gap. No prediction is edited. The companion record
`2026-11-20-memory-holdout-secondary.md` reads the same runs and so takes the same roots.

## Second deviation (2026-12-31), appended before the first look; the text above is unchanged

**Why now.** Both registered points have passed without a look. No outcome has been read by arm
since the gap at 3 holdout runs, which the companion record discloses. Everything below was decided
from counts of runs per arm, from file locations, and from two checks that did not split by arm: how
many runs had no confirmed finding, and whether the two copies of a run agree.

**Roots.** The five roots no longer hold every run directory. A walk of both drives found included
runs in two more places, where Codex made worktrees from December on. Counts since the window start:

| Roots | Included holdout runs | Included brief runs |
|---|---|---|
| the five roots | 36 | 71 |
| the seven roots | 37 | 83 |

Every look reads seven roots: the five, then `F:/Codex Chat`, then
`F:/AgentData/Codex-visualizations`. The two added roots hold no holdout run up to the 30th, so they
change neither look's date, only the brief runs at the second. Copies under `F:/Temp` are pytest
fixtures. VPS2 holds no included run that is missing here. Every included run's recorded arm equals
its hash, and no included holdout run had a non-empty brief.

**Runs whose directory is gone.** 74 more closed DIFF runs since the window start are in no
included run directory: 73 lost it with their worktree, and one kept it without an arm file. The bug
ledger (`~/.claude/cca-bugs`) kept copies of
their files. They do **not** enter the looks, because the ledger keeps a run only if it fixed
something or had an accepted false positive (`cca_checks/bugs/pending.py`, `capture`), a rule that
depends on the outcome. Among the run directories that remain, all 53 captured runs have a confirmed
L1 finding, and 9 of the 67 others have none. They are read as a sensitivity check that decides
nothing: the same analysis over run directories and ledger copies together, at that set's own 15th
and 30th holdout runs, with the arm from `summary.json`.

**Looks, taken late.** Runs are ordered by start (`memory_gap.run_time`). A look at N holdout runs
holds every included run that started no later than the Nth holdout run.

- First look: the 15th holdout run is `20261209T105244Z`, with 35 brief runs.
- Second look, only if the first interval includes 0: the 30th is `20261229T084216Z`, with 65 brief
  runs.
- Later runs are not read. They include every run made after PR 228 of 2026-12-31.

These are the runs whose directories exist today, not those that existed on the day each point was
reached: of the 13 holdout and 38 brief runs the five roots held on 2026-12-05, at least 1 and 8 have
been deleted since.

**Metrics.** Unlisted share follows the code, which counts distinct ids (`cited_ids`,
`unlisted_ids`). No other metric, prediction or exclusion changes. The companion record
`2026-11-20-memory-holdout-secondary.md` reads the same runs at the same looks.

## Result (2026-12-31)

**Status:** measured. Both looks were taken late, on 2026-12-31, from the run set fixed by the second
deviation above (commit `7f7a41d`), before any outcome by arm was opened. The apparatus check on
`20261028T133834Z` gave the registered values.

**The brief is not shown to add findings.** The interval includes 0 at both looks, so this record's
condition for "adds findings" is not met.

| | First look (15 holdout) | Second look (30 holdout) |
|---|---|---|
| window | 2026-11-04T12:58:53Z to run `20261209T105244Z` | the same start, to run `20261229T084216Z` |
| brief: runs, confirmed per run | 35, 6.314 | 65, 5.938 |
| holdout: runs, confirmed per run | 15, 7.467 | 30, 5.700 |
| gap (brief minus holdout) | -1.153 | +0.238 |
| Welch 95% interval | -4.925 to +2.620 | -2.416 to +2.892 |

| Prediction | First look | Second look | Outcome |
|---|---|---|---|
| 1. gap about +1.0; falsified at 0 or below, or above +3 | -1.153 | +0.238 | falsified at the first look; at the second inside the range, below the forecast |
| 2. the first interval includes 0 | it does | | held |
| 3. citation share 10% to 30% | 52/221, 23.5% | 72/386, 18.7% | held |
| 4. cited precision not more than 0.05 below uncited | 0.929 (52/56) against 0.914 (169/185) | 0.947 (72/76) against 0.946 (314/332) | held, with no visible difference |
| 5. unlisted under 10% of cited ids | 0 of 50 | 0 of 78 | held |

Wilson 95% intervals at the second look: citation share 0.151 to 0.228, cited precision 0.872 to
0.979, uncited precision 0.916 to 0.965. They treat findings as independent, which findings of one
run are not. 55 of the 65 brief runs carry an attribution; the confirmed findings of the other 10
count as uncited.

**Excluded, by reason.** In the first window: hunt 20, deferred 30, FAST 1, no arm 1. In the second:
hunt 30, deferred 67, FAST 3, unreadable 99, no arm 1. The unreadable ones are, with at most one
exception, runs of the FIX mode that CCA gained in December, which the script does not know. 73
entries have no readable time and are in no window.

**Sensitivity, decides nothing.** With the ledger copies added, at that set's own 15th and 30th
holdout runs: gap +0.767 (-3.324 to +4.858; 40 brief runs) and -0.064 (-2.753 to +2.625; 67 brief
runs). The same answer.

**What taking the looks late means.** The decision rule is the registered one, and runs after the
30th were not used. But the sets are the runs whose directories still exist: at least 1 holdout and
8 brief runs counted on 2026-12-05 are gone. Whether deletion depends on the arm was not tested.
Before this reading I had also printed confirmed P1 and P2 counts per run since 2026-11-20 with run
ids, for another study, without splitting them by arm.

**Confounds inside the window.**

- **Auditor model.** Runs do not record it. Session files on this machine show Claude auditors on
  `claude-opus-5-5` until mid December and almost all on `claude-opus-5-6` after. The change reaches
  both arms, but they are spread unevenly over time: 5 of 30 holdout runs are from November, against
  20 of 65 brief runs.
- **Client.** 17 of 30 holdout runs were Codex runs, against 23 of 65 brief runs.
- **Pipeline.** Many CCA releases landed in the window, among them L5.4 (2026-11-22), checks of
  behavioural P3 findings (2026-12-07) and per-fix runs (2026-12-25). They reach both arms.
- **The brief itself.** Lessons joined the ledger about 2026-11-05, and whole-file briefs got a
  budget per file on 2026-12-18. PR 228, which puts lessons first, merged on 2026-12-31, after the
  last run read here, so its order is not measured.
- **Weak contrast.** 6 of 65 brief runs had an empty brief and 5 have no readable receipt. RE-call's
  auditor hook logged 40 timeouts and 15 disagreements between open runs about the arm in the
  window; the log does not say which included runs they touched. A run that got the wrong brief
  pulls the gap toward 0.

**Gap to the prediction, and what follows.** I forecast about +1.0 and measured +0.238. The interval
leaves out a gain above about 2.9 findings per run, half of a normal run's count, but not +1, 0 or a
loss of up to 2.4. This is not evidence of no effect. With this spread, seeing +1.0 with 80% power
needs about 400 holdout runs and 880 brief runs, some 13 times this sample, so more runs of this
kind will not settle it soon.

This was the last look. The record calls for a PR that turns the holdout off; that is the owner's
decision and is not part of this change.

## Holdout turned off (2026-12-31)

By the owner's decision after the last look. The package was already off unless the environment sets
`CCA_MEMORY_HOLDOUT=1`, so what turned it off was removing that variable from the Claude Code and
Codex settings of the measuring machine, at 2026-12-31T13:06:51Z. A session that was already open
keeps the variable until it is restarted. No code changed: the switch, `memory_gap.py` and
`memory_secondary.py` stay, so the result can be read again.
