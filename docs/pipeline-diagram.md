# Pipeline Diagram

## Overview

CCA-Audit runs a deterministic, **tiered** pipeline. A single `/audit-fix` command auto-selects a
tier (FAST / STANDARD / DEEP) from the diff's size and risk, then runs the matching stages. The key
insight is **parallel auditors with non-overlapping scopes** — each auditor is the sole authority for
its domain, eliminating duplicate findings — wrapped in verification gates that keep false positives
and regressions out.

## Full Pipeline (STANDARD / DEEP)

```mermaid
flowchart TD
    A["Step 0: Detect Target Files"] --> B["Step 0.5: Language, Tooling & Domain Detection"]
    B --> T["Step 0.6: Tier Selection (FAST / STANDARD / DEEP)"]
    T --> C["Step 1: Launch Parallel Auditors"]

    C --> C1["Code Quality"]
    C --> C2["Bug Scanner"]
    C --> C3["Security"]
    C --> C4["Performance"]
    C --> C5["Documentation"]
    C --> C6["Environment"]
    C --> C7["Conditional: High-Stakes / Numeric / Data / Dep / Deploy"]

    C1 --> D["Step 2: Consolidate & Deduplicate"]
    C2 --> D
    C3 --> D
    C4 --> D
    C5 --> D
    C6 --> D
    C7 --> D

    D --> V["Step 2.5: Verify findings (anti-hallucination)"]
    V -->|"no-fix mode"| STOP["Report & Exit"]
    V --> E{"Step 3: Fix Plan"}
    E --> L["Step 6: Architect decides the false positives, the audit run closes"]
    L --> Q{"The fix queue: next P1 or P2?"}
    Q -->|"one finding, a run of its own"| F["Step 4: Implement the Fix (red→green for code fixes)"]
    Q -->|"none left"| END["Report, then offer the deferred pass"]

    F --> G["Step 5: Re-verify (tests + lint)"]
    G --> FA["Step 5.4: Fix Audit (siblings, new mechanisms, size; auditors on the fix hunks)"]
    FA -->|"confirmed P1/P2 in fix code, or an unresolved sibling"| F
    FA --> R["Step 5.5: Regression Diff (anti-regression)"]
    R --> H{"Step 6: Architect Gate + fix→finding map"}

    H -->|"APPROVED"| I["Step 7: One commit"]
    H -->|"REVISE"| F
    H -->|"BLOCKED"| BLOCK["Fix reverted, finding left to a human"]
    BLOCK --> Q
    I --> M{"Merge with the open fixes and test"}
    M -->|"clean"| PR["Push and open its pull request"]
    M -->|"conflict or red"| W["Waiting, until continue"]
    PR --> Q
    W --> Q
```

The **FAST** tier runs only the 3 core auditors (security, bug, code), verifies P1 findings in
Step 2.5, runs only the deterministic checks of Step 5.4 (no auditor pass), and skips Step 5.5. On FAST, P2 and P3 findings are recorded DEFERRED rather than fixed, and offered to the deferred pass.

## Step-by-Step

### Step 0: Detect Target Files

Determines which files to audit based on arguments:
- **Default**: all uncommitted changes (staged + unstaged vs HEAD) plus untracked files.
- **`commit N`**: diff of last N commits.
- **`files path1 path2`**: specific files only.
- **`hunt path1 path2`**: **hunt mode** — audit the named paths IN FULL (no diff) for pre-existing
  bugs, for a codebase you did not write. Sets `MODE = HUNT`; every other mode is `MODE = DIFF`.

If no changes found, the pipeline stops immediately.

### Step 0.4: Target Viability Pre-flight (hunt mode only)

Before any auditor runs against a repo you don't own, five gates must pass, else the pipeline STOPS:

| Gate | Rejects when |
|------|--------------|
| **Alive** | archived / deprecated / no commits in ~90 days / archive banner in the README |
| **Accepts contributions** | no `CONTRIBUTING.md` and no external merged PR in 6 months |
| **Test harness** | no runnable test suite (nowhere to put the red→green repro) |
| **Language** | transpiled / generated output rather than hand-written source |
| **Money / irreversible surface** | *(not a reject — decides whether the STAKES/NUM auditors dispatch)* |

This is the step that stops you auditing a corpse: a repo can have real code, real tests, and the
right bug class, and still carry a "no longer maintained" banner that makes any fix unmergeable.

### Step 0.5: Language, Tooling & Domain Detection

Auto-detects from file extensions and project files:

| Signal | Detection |
|--------|-----------|
| `.py` files | Python — looks for pytest, ruff |
| `.ts`/`.tsx` files | TypeScript — looks for jest/vitest, eslint |
| `.go` files | Go — uses `go test`, `golangci-lint` |
| `.rs` files | Rust — uses `cargo test`, `clippy` |

It also maps the diff to **domains** (high-stakes, numeric, data, dependency, deployability) to decide
which conditional auditors to dispatch.

**Detecting a language is not the same as being able to settle claims about it.** The table above
drives the auditors, which read code as text and work on anything. The *deterministic* layer covers
only Python, Rust and TypeScript (`definedness`, `type` and `nullability` there), and it says so
per file: `python -m cca_checks capabilities --file <F>` returns
the claim types settleable there, plus any whose tool is missing locally. Step 0.5 reports that as a
`COVERAGE:` line, so a run in which everything rode LLM adjudication is visible rather than inferred.

### Step 0.6: Tier Selection

Picks the tier from the diff:
- **DEEP** if the diff touches a high-stakes or numeric path (never auto-downgraded), or `deep` is forced.
- **FAST** if the diff is trivial (small, low-stakes, non-deploy), or `fast` is forced.
- **STANDARD** otherwise.

### Step 1: Parallel Auditors

The applicable auditors launch **simultaneously** (not sequentially). Each receives the file list, the
diff command, detected languages, the project context, and the canonical **findings schema**. Each
returns its findings as a structured JSON array (the authoritative output the orchestrator consumes).

### Step 2: Consolidate & Deduplicate

Findings are merged deterministically on `(file, line, category)`:
1. **Same `(file, line, category)`** — merge into one finding, keep highest severity.
2. **Same category on the same file within ±3 lines** — merge, cite all source auditors.
3. **Missing config/table/grant findings** — flagged for Step 2.5 verification (common false positive).

### Step 2.5: Findings Verification (anti-hallucination)

Before any fix, findings are re-checked against the real code by an `fp-check` agent: does the issue
exist, is it in changed code, is the impact real, does it contradict a settled decision, or is it
already reported/fixed upstream? FAST verifies P1 only. STANDARD and DEEP verify P1, P2, and every
P3 whose defect class claims a behaviour change; only a P3 of class `performance`, `test-weakness`,
`doc-drift`, `duplication` or `maintainability` is passed on unverified. A missing check is judged
against the code's own stated contract, which includes a value the docs or sibling code state for
the same setting: no caller reaching it today never refutes it, and a defect
that no contract covers and no caller reaches goes to the owner as UNCERTAIN (`"lane": "design"`).
Verdict per finding: CONFIRMED / FALSE_POSITIVE / DUPLICATE (hunt mode — cite the upstream URL) /
UNCERTAIN.
False positives and duplicates are dropped; uncertain ones are escalated to the user (never fixed
blind). **High-stakes P1 findings** get an adversarial **2-of-3** check (three independent skeptics,
default-to-refute) on the DEEP tier — **except** findings whose verdict already rests on a tool
artifact (`pyright`, `clippy`, `tsc`, `cargo`, `ast`, `semgrep`, `pytest`, `hypothesis`), notably a `NUM-*` P1
carrying a `hypothesis` artifact. The artifact settles it; an LLM majority does not get to outvote a
falsifying example. Conversely, on DEEP a `NUM-*` P1 may **not** enter the fix plan without that
artifact.

### Step 3: Fix Plan

From CONFIRMED findings only:
- **P1 Critical**: always queued for a fix.
- **P2 High**: queued after the P1s, unless `p1-only` mode.
- **P3 Nice-to-have**: deferred (and P2 under `p1-only`); after the run closes, the deferred pass is offered (see `audit-fix.md` § Second Pass).

In `no-fix` mode, the pipeline reports findings + verdicts and stops here.

The audit run fixes nothing itself. After it closes, each queued finding gets a run of its own
(`pipeline start --mode FIX`), one after another: Steps 4 to 7 below, for that finding alone. The run
carries the audit's verdict over while the files the finding cites are unchanged, and has the finding
judged again when one changed. A fix that gets a pull request of its own starts from the default branch
as it is then, fetched first, so it holds the fixes merged before it
([configuration.md](configuration.md) names the exceptions). A deferred run queues its P1 and P2 findings the same way and
fixes its P3 findings together, in one commit.

### Step 4: Implement Fixes

Each fix is applied with minimal diffs (fix ONLY what was confirmed; no unrelated refactoring; no test
structure changes unless a test is wrong; uncertain fixes flagged BLOCKED). On STANDARD/DEEP, each
fix that changes code, whatever its priority, follows **red→green**: write a failing test that reproduces
the bug, then fix, then confirm green. A code fix that cannot fail first is reverted and left to a
human: its finding ends `blocked` in a fix run, and is declared parked in L4 in a deferred run.

### Step 5: Re-verify

Runs the detected test and lint commands — baseline plus any new P1 tests must pass; linter clean on
changed files. If tests fail: diagnose, fix, re-run.

### Step 5.4: Fix Audit

The fixes are code too, and until here nothing has hunted bugs in them. `python -m cca_checks fixaudit
check` takes the fix diff (the working tree against the tree stored when Step 3 was recorded) and
lists, per fix: every other site of the pattern it changed (each one fixed, or justified
`not_applicable`), every new mechanism it adds (a process launch, a lock, a timeout, a parser, a file
write; each needs a test of its own failure), and whether it is much larger than its finding needs
(then it says why). On STANDARD/DEEP, up to 4 auditors then read only the fix hunks, `fp-check`
verifies what they report. The audit is scoped to the run's own diff: a confirmed finding of any
priority on a line the fix diff changed (or at a listed sibling site) goes back to Step 4, and one
anywhere else goes to the run's backlog, never into the loop. The loop is capped at 3 cycles
per finding, counted by code; a finding at the cap has its fix reverted and stays in the queue as
`parked`, and `/audit-fix continue` gives it one more cycle with a brief of its attempts. After that,
or when a P3 reaches the cap or is declared parked in a deferred run, it goes to a human.
`python -m cca_checks fixaudit record` records the layer only when every check holds.

### Step 5.5: Regression Diff (anti-regression) — STANDARD / DEEP

A `differential-review` agent reviews ONLY the fix diff, mapping each hunk to the finding it serves and
flagging any behaviour change outside scope. Verdict per hunk: SAFE / SCOPE_CREEP / REGRESSION_RISK.

### Step 6: Architect Gate

A read-only final reviewer assesses the diff of the run, which in a fix run is one finding's (it has no write tools — it returns REVISE with
instructions rather than fixing anything itself):

| Assessment | Criteria |
|------------|----------|
| Completeness | All P1/P2 findings resolved |
| Quality | Fixes follow project conventions |
| Correctness | No regressions introduced |
| Security | No new vulnerabilities |

On STANDARD/DEEP it also emits a **fix→finding mapping** table — an orphan P1 (or a P1 missing its
red→green test) or a phantom fix forces a REVISE. Verdicts: **APPROVED** (commit) / **REVISE** (re-fix,
re-verify, max 3 iterations) / **BLOCKED** (needs human).

### Step 7: Commit

Makes exactly one commit for the finding, and the run closes. `pipeline queue check` then merges it, on
a detached HEAD, with the current default branch and every fix of the queue whose pull request is open,
and runs their tests on the result. When that is clean it prints the `git push` and `gh pr create`
commands; the client runs them, and `pipeline queue opened` records the pull request once GitHub shows
the commit in it. A fix that conflicts, or turns a test red, waits for the pull request it clashes with;
one whose push was refused is put on hold with `pipeline queue hold`, and the next finding is taken.
`/audit-fix continue` takes the queue up again later. In an audit of a branch's own changes each fix is
a commit on that branch instead, in its one pull request.
