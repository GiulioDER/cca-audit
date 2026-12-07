# Converge mode: bug-focused, automated hunt rounds (design draft)

> This is a record. It is kept because code, a test or evidence cites it; it may name paths that have since moved, and it is not an instruction. What is current is in the live documents named in [AGENTS.md](../../AGENTS.md).

**Status:** draft for owner review, 2026-12-07. Sections 4 and the runs-per-round default updated
the same day from the seeding score.

**Evidence:** the convergence experiment on RE-call `recall/retrieval_plan.py` (recall-lab
`research/cca-convergence/`, pre-registration `2026-12-06-cca-convergence-retrieval-plan.md`):
four rounds of three no-fix DEEP hunts, a diff audit of each fix commit, then three seeded hunts.
Proven P1+P2 per round: 5, 2, 2, 0. One module, so every number below is a single observation.

## 1. Goal

One command takes a module to "no proven P1 or P2" without a person between rounds, except for
the questions only a person can answer:

```
/audit-fix converge <paths> [--runs K] [--max-rounds N] [--budget TOKENS]
```

## 2. What CCA already has, and what is missing

| piece | exists today | used by converge mode |
|---|---|---|
| whole-file hunt, forced DEEP, L1 to L2.5 | `hunt <paths>` | each round's runs |
| fix with red-to-green proof, L3 to L5 | fix mode | the fix lane |
| audit of the fix itself, with a repair loop and a cap of 3 per finding | L5.4 | after every round's fixes. In the experiment this was the manual diff audit, and it caught both bugs my own fixes introduced |
| a reduced roster (code, bug, security) | FAST tier | starting point for the bug roster |

Missing, and built here: several independent runs per round, grouping their findings into bugs,
a triage that keeps unprovable findings out of the fix lane, the round driver with a stop rule,
and a record of decided findings so later rounds stop re-confirming them.

## 3. The round

1. **Hunt.** K independent `hunt no-fix` runs on the same tree, fresh contexts, in parallel.
2. **Group.** Findings from different runs are one bug when one fix makes all their tests pass
   (the rule the experiment used by hand). Mechanically: candidate groups by file, function and
   defect class; the fixer writes one red test per group and records which findings it covers.
3. **Triage**, one lane per group:
   - *provable*: a test can fail on the current tree. Goes to the fix lane.
   - *design*: the code does what its stated contract says (docstring, docs), so no test can
     fail. Goes to an owner queue and is not fixed by the loop. Example: G1, the filterless route
     outranking `default_route`, confirmed by every run in all four rounds until the owner decided.
   - *side list*: documentation, deployment, out-of-module, maintainability. Recorded, never
     blocking. In the experiment these were most of the confirmed findings from round 2 on (32 of
     50 confirmed had no red proof).
4. **Fix lane.** The existing L3 to L5.4 path: red-to-green test, the red proof ledger row where
   the repository keeps one, then the fix audit loop. Test selection must cover every test file
   that reaches the module, not only those that import it: in round 1 the 11 importing files
   missed a helper in a twelfth file that the fix broke.
5. **Stop rule.** Two consecutive rounds with zero proven P1 or P2, or N rounds (default 4), or
   the budget. The owner queue and the side list are reported, not counted.

**Known findings.** Each round after the first receives the decided and side-listed groups so its
verifiers do not re-confirm them. This saves L2.5 work but breaks the independence a measurement
needs, so it is off when converge mode is used as an experiment apparatus.

## 4. Roster: bugs only (owner proposal, 2026-12-07)

Converge mode dispatches code, bug (with its STAKES and DAT variants), security and env auditors.
Doc, deploy, numeric, performance and dependency auditors do not run in converge mode; the normal
`/audit-fix` keeps them.

Evidence from the experiment, all 9 proven bugs, by the auditors that raised them in any run:

| bug | raised by | kept by the bug roster |
|---|---|---|
| F1 to F5 (round 1) | at least one kept auditor each | 5 of 5 |
| G2, G3 (round 2) | at least one kept auditor each | 2 of 2 |
| H1, H2 (round 3) | at least one kept auditor each | 2 of 2 |

Credits by auditor across the 9 bugs: bug (with STAKES and DAT) 15, code 7, env 4, security 3,
doc, deploy and numeric 4 together. No proven bug was raised only by doc, deploy or numeric. Those auditors, with performance, raised
16 of the 50 confirmed findings, none provable.

Seeding check (recall-lab `research/cca-convergence/seeding/score.md`): the three seeded runs
caught 8 of 10 planted bugs pooled, 7, 7 and 8 per run. Every catch was raised by bug-auditor or
its STAKES and DAT variants; none depends on a dropped auditor. One confirmed finding came from
numeric-auditor alone (leg limits accept `True` or `2.5` on direct construction); it is real but
unreachable from the config path, the same class as the unproven group of the hunting rounds.
Caveats: one module, with little arithmetic; the numeric auditor stays available when domain
detection finds numeric code.

**Verification policy, not the roster, lost the two missed seeded bugs.** Every run raised both
at L1. One was rated P3 and deferred unverified in all three runs; the other was rejected by
fp-check because today's only production caller cannot trigger it, though the code had removed a
constructor check. Converge mode therefore:

- verifies P3 findings that claim a behaviour change (a wrong default, a missing check), instead
  of deferring them; style and duplication P3 stay deferred;
- has fp-check judge a missing check against the constructor's or function's own contract, not
  only against current callers, and route "real but unreachable today" to the design lane rather
  than to FALSE_POSITIVE.

The malformed-input auditor considered earlier is dropped: the seeded misses were not misses of
the auditors.

## 5. Speed

Per round today: K DEEP hunts, the fixes, the fix audit, the architect gate. Proposed:

- hunts run in parallel, as they did in the experiment;
- the fix audit stays every round (it found both fix-introduced bugs);
- the architect gate runs once on the final diff instead of once per round;
- the reduced roster drops the doc, deploy, numeric, performance and dependency auditors and
  their L2.5 verification.

Token and time savings are not estimated here; the evaluation measures them.

## 6. Where a person decides

- design-lane findings (owner queue);
- a finding parked after 3 fix cycles (existing L5.4 cap);
- the final merge.

## 7. Evaluation (pre-registered before it runs)

Run converge mode on a second module with a seeded copy, against the manual procedure of the
experiment. Compare: proven bugs found, seeded catch rate, fix-introduced bugs, tokens, wall time.
Prediction and falsification written in recall-lab before the first run.

## 8. Build slices, each testable alone

1. `--profile bugs`: the roster of section 4 on a hunt. Smallest slice, usable at once.
2. Cross-run grouping and triage, with the group-to-test record.
3. Round driver: state across rounds, stop rule, budget, report.
4. Known-findings feed, off in experiment mode.
5. Verification policy of section 4: behavioural P3 verified, contract-based fp-check.

## Open questions

- K, runs per round: 3 in the experiment, where run overlap on proven bugs was 76% (13 of 17). On
  the seeded file any two runs together caught 7 or 8 of the 8 that three caught, so 2 runs per
  round is the proposed default; one module, so the evaluation of section 7 checks it.
- Whether the design lane can be detected mechanically (finding contradicts no stated contract)
  or needs the verifier to say so.
