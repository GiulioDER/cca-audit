# CCA lite in opencode

`/cca-lite` is CCA for [opencode](https://opencode.ai) with one agent and no subagents, sized for
a small local model. It is not `/audit-fix`: nothing reviews the agent's work but the tools and
the gate. What it keeps is the gate itself. Every step is recorded with
`python -m cca_checks pipeline` at the LITE tier, and a step the gate refuses is not done.

## Install

```bash
pip install 'cca-audit[verify]'   # in the Python that opencode's shell runs
cca-audit install-opencode         # into ~/.config/opencode/commands/
cca-audit install-opencode --target .opencode   # or for one project only
```

A differing `cca-lite.md` already there is kept as `cca-lite.md.bak`. Then, in opencode, from the
project to audit:

```
/cca-lite                  # the uncommitted changes
/cca-lite no-fix           # report only
/cca-lite files src/app.py
/cca-lite commit 2
```

The command asks for a narrower scope past 400 changed lines or 8 files.

## What the LITE tier enforces

| Layer | On LITE |
|---|---|
| L1, L2 | the agent's findings, recorded with the schema `/audit-fix` uses |
| L2.5 | each CONFIRMED or FALSE_POSITIVE row names the `check` claim or `repro` test that settled it in `settled_by`; `record L2.5` runs that tool again and refuses a row whose verdict it does not reproduce, or that names none. DUPLICATE is refused. A finding no tool settled is UNCERTAIN (P1) or DEFERRED (P2, P3) |
| L2.6, L5.5 | not owed: there is no auditor ledger and no regression reviewer |
| L3 | only CONFIRMED findings are planned |
| L4, L5 | the fixes and their tests |
| L5.4 | the deterministic fix audit (`fixaudit check` and `record`), as on FAST |
| L5.6 | owed whenever the run fixes; `tautology verify --record` refuses until every planned fix, P2 included, has a RED proof |
| L6 | not owed: no architect. Its false positives therefore never become suppressing records |

A LITE run starts in DIFF mode only and takes no `--auditor`. Record L2.5 from the repository
root: the checkers resolve the findings' files against the working directory.

## What it does not give you

- No independent second look. A finding the tools cannot settle stays unverified and is never
  fixed; the report lists it as a lead.
- No hooks. opencode runs none of CCA's Claude Code hooks, so nothing stops a commit while a run
  is open; the command tells the agent never to commit.
- The repro tests live under `.claude/audits/repro/`, which the tree fingerprint ignores, so a
  `no-fix` run leaves the project untouched.
