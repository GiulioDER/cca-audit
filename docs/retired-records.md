# Retired records

The dated plans and specs below were the working notes behind features that have since shipped.
They were removed from the tree on 2026-11-28 because a fresh reader took them for current
instructions: several name paths that later moved. Each is kept in git history; the command in
its row prints it as it last stood.

What they describe now lives in the live documents: [v3-design.md](v3-design.md) for the
verifier's design, the [feature map](feature-map.md) for where each feature is documented and
tested, and [CHANGELOG.md](../CHANGELOG.md) for when it changed.

These records stay in the tree, with a banner, because code, a test or evidence cites them:
[fresh corpus scale](specs/2026-07-24-fresh-corpus-scale-design.md),
[bug ledger](superpowers/specs/2026-10-11-cca-bug-ledger-design.md),
[auditor memory attribution](superpowers/specs/2026-10-28-auditor-memory-attribution-design.md),
[fix audit loop](superpowers/specs/2026-11-22-fix-audit-loop-design.md)
and [per-bug fix runs](superpowers/specs/2026-12-25-per-bug-fix-runs-design.md).

| Record | Print it |
|---|---|
| CCA v3.0-min: Deterministic Verification: Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-07-09-v3-deterministic-verification.md` |
| v3.1: type + nullability Claims via pyright: Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-07-10-v3.1-type-nullability.md` |
| v3.2: taint Claims via semgrep: Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-07-10-v3.2-taint-semgrep.md` |
| Numeric Differential Oracle Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-07-21-numeric-differential-oracle.md` |
| Substrate-Differential Check Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-07-21-substrate-differential.md` |
| Gate Every Step Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-10-gate-every-step.md` |
| CCA bug ledger (backfill) Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-11-cca-bug-ledger.md` |
| Deferred Pass Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-11-deferred-pass.md` |
| Remote semgrep Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-11-remote-semgrep.md` |
| CCA Forward Ledger Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-13-cca-forward-ledger.md` |
| Prior Bugs in the L1 Brief Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-20-prior-bugs-in-l1-brief.md` |
| Auditor Memory Attribution Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-28-auditor-memory-attribution.md` |
| Single File Anchor Recovery Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-10-28-single-file-anchor-recovery.md` |
| TypeScript tsc Backend Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-11-11-typescript-tsc-backend.md` |
| Fix Audit Loop Implementation Plan | `git show 4313626:docs/superpowers/plans/2026-11-22-fix-audit-loop.md` |
| v3.1: type and nullability claims via pyright | `git show 4313626:docs/superpowers/specs/2026-07-10-v3.1-type-nullability-design.md` |
| v3.2: taint claims via semgrep | `git show 4313626:docs/superpowers/specs/2026-07-10-v3.2-taint-semgrep-design.md` |
| Numeric differential oracle: design | `git show 4313626:docs/superpowers/specs/2026-07-21-numeric-differential-oracle-design.md` |
| Substrate-differential check: design | `git show 4313626:docs/superpowers/specs/2026-07-21-substrate-differential-design.md` |
| Gate every step of the CCA pipeline | `git show 4313626:docs/superpowers/specs/2026-10-10-gate-every-step-design.md` |
| Offer a gated second pass over deferred findings | `git show 4313626:docs/superpowers/specs/2026-10-11-deferred-pass-design.md` |
| Remote semgrep: settling taint claims where semgrep cannot run locally | `git show 4313626:docs/superpowers/specs/2026-10-11-remote-semgrep-design.md` |
| Anchor recovery from single production file fixes | `git show 4313626:docs/superpowers/specs/2026-10-28-single-file-anchor-recovery-design.md` |
| TypeScript backend, stage 1: tsc settles definedness, type and nullability | `git show 4313626:docs/superpowers/specs/2026-11-11-typescript-tsc-backend-design.md` |
