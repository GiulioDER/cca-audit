# Pre-registration for the Pyright pilot

**Date** 2026-12-28. **Status** predicted, measurement pending.

## Question

Does the Pyright pilot surface seeded Python regressions at CCA discovery and L5, and reject incomplete analyzer output, compared with release `v0.21.0`?

## Prediction and falsification

* Pre-L1 discovery surfaces at least two of three seeded defects (`reportUndefinedVariable`, `reportOptionalMemberAccess`, `reportReturnType`) with no candidates on their three repaired controls and no candidates for a pre-existing, line-shifted diagnostic. The current pipeline has no pre-L1 tool intake. This measures the new deterministic surface without an auditor.
* L5 reports the one seeded type regression in a fix despite a recorded passing test command. The unchanged and line-shifted debt control adds no regression. A regression receipt does not change the L5 gate result. The current pipeline records the tests and supplies no independent type receipt.
* The adapter returns `UNCERTAIN` through the public point-check CLI for all three bad-result controls (missing diagnostics list, non-object JSON, tool failure). A valid clean result remains decisive. A valid diagnostic still confirms.

An arm falls short if its prediction fails. In particular, any false claim settlement from incomplete output, any new advisory finding on a clean control, or any L5 gate change is a failure of that arm.

## Measurement

Use the paired CLI fixtures in `tests/test_pyright_pilot.py`, with `python -m pytest -q tests/test_pyright_check.py tests/test_pyright_pilot.py`. Run matched CLI scenarios against `v0.21.0` and the pilot using the same installed Pyright binary and Python interpreter. Record candidate and regression counts by scenario, invalid-result dispositions, clean control results and the L5 record outcome. Record raw results and exact commands in the pilot report. Check that the adapter and the stage integration tests fail for their asserted behavior before trusting green. A mock subprocess response exercises validation. Real Pyright against synthetic Git trees exercises discovery and L5.

## Prior evidence and limits

The December 28 workflow report established that current CCA settles per-finding claims with Pyright and treats some incomplete result envelopes as silent. RE-call history on the Pyright inline-directive fix informed the use of an owned profile and explicit coverage gaps. This small, selected corpus tests the deterministic mechanisms and controls. It cannot estimate overall audit recall, performance, or LLM uplift. The same checker and runtime must be used for both arms. L5 is advisory, and the pilot scope is selected Python DIFF paths and changed Python fix paths.

## Result on 2026-12-28

**Status** measured with Pyright 1.1.411 on Windows. The baseline was `v0.21.0`.

* Pre-L1 discovery surfaced 3 of 3 seeded diagnostic classes. The baseline had no deterministic intake at this stage. The pilot flagged none of the 3 clean controls and correctly excluded the line-shifted debt and the changed file outside the selected scope. The prediction was at least 2 of 3 seeded classes and no findings on the specified controls.
* L5 recorded the 1 seeded regression and cleared the diagnostic after repair, while retaining the same L5 gate state. The shifted debt did not count as a new regression. The baseline recorded L5 without a type receipt. This met the prediction.
* All 3 malformed-result controls returned `UNCERTAIN`. The baseline refuted the claim on 2 and raised `AttributeError` on 1. The real positive and guarded control retained their original checker verdicts. This met the prediction.

Reproduce the two workflow scenarios with `python -m pytest -q tests/test_pyright_pilot.py`. For the baseline, copy the same test file into a separate `v0.21.0` checkout and set `CCA_PYRIGHT_BASELINE_COMPARISON=1` before the command. Reproduce the response validation cases with `python -m pytest -q tests/test_pyright_check.py -k invalid_pyright_response`. The paired cases measure deterministic stage behavior. They leave end-to-end finding yield, production false positive rates and run overhead unmeasured.
