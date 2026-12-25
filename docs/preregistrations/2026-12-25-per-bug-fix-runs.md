# Pre-registration: does fixing one bug per run introduce fewer new bugs?

**Date:** 2026-12-25   **Status:** predicted, not yet measured

Design: `docs/superpowers/specs/2026-12-25-per-bug-fix-runs-design.md`. Branch
`claude/per-bug-fix-runs`. No fix run has been made with it yet outside the test suite.

## The question

- **Q1 (new bugs per fix).** In fix runs (mode FIX), how many findings does the fix audit (L5.4)
  confirm per planned fix, against the same rate in the batch runs before the change?
- **Q2 (approval).** In what share of fix runs that reach the architect gate is the first L6 verdict
  APPROVED?

## What I predict

- **Q1:** between 0.4 and 0.8 confirmed fix audit findings per fix, against 1.30 before. That is a cut
  of about 40% to 70%.
- **Q2:** at least 70% approved the first time. There is no baseline: a batch run gives one verdict
  for all its fixes, so the two shares are not the same measure.

## What would falsify this

- **Q1:** a rate of 0.98 or more (a cut under 25%), or a cut whose 95% bootstrap interval, resampling
  runs, includes zero.
- **Q2:** under 60%.

## How it will be measured

- **Q1, metric:** confirmed fix audit findings per planned fix. Numerator: rows with verdict
  CONFIRMED in every `runs/<run_id>/fixaudit-pass-<k>.json`. Denominator: the ids in `to_fix` of
  `runs/<run_id>/L3.json`. Runs without a kept fix audit pass are left out on both sides.
- **Q1, before:** every stored run on this workstation with an L3, an L4 and a kept pass, computed
  2026-12-25: 41 runs, 254 fixes, 1.30 per fix. By fixes planned: 1 fix, 0.25 (4 runs); 2 to 3, 0.79
  (13 runs); 4 to 6, 1.43 (11 runs); 7 or more, 1.39 (13 runs).
- **Q1, after:** the first 30 closed fix runs with a kept pass, counting a finding's second run
  separately. One look, then the result goes under this line whatever it says.
- **Q2, metric:** share of those runs' first recorded L6 verdicts that are APPROVED, over the runs
  that recorded any L6. The run's own files keep only the last verdict, so the first is read from
  the session transcripts: the first `pipeline record L6 --detail` of each run. A run whose
  transcript is missing is reported as unknown, not counted either way.
- **Cost, reported with no prediction:** wall time from `pipeline start` to `pipeline close`, per
  bug.

The baseline is recomputed by this script, given the directories that hold `.claude/audits/runs`:

```python
import glob, json, pathlib, sys
runs = {}
for root in sys.argv[1:]:
    for d in map(pathlib.Path, glob.glob(root + "/.claude/audits/runs/*")):
        passes = list(d.glob("fixaudit-pass-*.json"))
        if passes and (d / "L3.json").exists() and (d / "L4.json").exists():
            read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
            fixes = len(read(d / "L3.json").get("to_fix", []))
            found = sum(f["verdict"] == "CONFIRMED" for p in passes for f in read(p)["findings"])
            runs[d.name] = (fixes, found)
rows = [r for r in runs.values() if r[0]]
print(len(rows), sum(r[0] for r in rows), sum(r[1] for r in rows) / sum(r[0] for r in rows))
```

## What I already know

- The table above is a correlation over few single-fix runs. It is the reason to expect a cut, and
  it is weak: four runs planned one fix.
- 2026-11-21, this repository: 7 of 7 confirmed P2 findings of one run were in the code of the run
  before it (`docs/preregistrations/2026-11-22-fix-audit-loop.md`).

## Confounds I can name now

- **Harder bugs in larger batches.** If so the rate falls with no help from the change. Splitting the
  "after" rate by priority and by tier shows some of it, not all.
- **P3 fixes.** Batch runs planned P1 and P2, and deferred runs planned P3 as well; a fix run holds
  only P1 or P2.
- **A single fix gets fewer auditors.** The fix audit dispatches by the hunks it sees, so a smaller
  diff can be read by fewer auditors and yield fewer findings with as many bugs in it.
- **Later findings are not counted.** A bug that no gate sees until a later audit is missing from both
  sides. `caused_by` edges of the ledger would show it, later.
- A paired comparison, the same confirmed findings fixed both ways, would settle it. This record does
  not claim to.

## Correction 1 (2026-12-25, before any fix run)

Appended; nothing above is edited. No fix run had closed on this workstation when this was written:
none of the stored runs below has a `queue.json`.

- **The baseline is wrong.** The merge review of the change ran the script above over the 129
  checkouts on this workstation that hold stored runs. It does not give the 41 runs, 254 fixes and 1.30
  recorded above, which name no directories and could not be reproduced. Measured 2026-12-25 20:17
  local time: **103 runs, 714 fixes, 0.76 per fix** (542 confirmed). By fixes planned: 1 fix, 0.18 (11
  runs); 2 to 3, 0.46 (28 runs); 4 to 6, 1.05 (27 runs); 7 or more, 0.74 (37 runs). The rate does not
  rise steadily with the size of the batch, as the first table suggested.
- **The client matters more than the batch size.** Codex: 53 runs, 407 fixes, 0.26. Every other
  client: 50 runs, 307 fixes, 1.43. A set of new runs from one client, compared with the pooled
  figure, would mostly measure which client ran.
- **What this does to the prediction.** The predicted range for Q1, 0.4 to 0.8, stands as written, but
  it holds the corrected baseline, so a result inside it is no longer evidence of a cut.
- **How Q1 will be read.** The new rate is compared with the baseline of the same client, 0.26 or
  1.43, and the two comparisons are reported separately. The rule above is kept: a cut under 25%, or a
  95% bootstrap interval of the cut that includes zero, falsifies it for that client. That is a rate
  above 0.19 for Codex and above 1.07 for the others.
- **Single fixes were already low.** Runs that planned one fix had 0.18 in the old pipeline, over 11
  runs. A new rate near that shows small runs behaving as small runs did, and does not by itself
  credit the change.
