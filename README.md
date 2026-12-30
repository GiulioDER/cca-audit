<p align="center">
  <a href="https://github.com/GiulioDER/cca-audit/actions/workflows/ci.yml"><img src="https://github.com/GiulioDER/cca-audit/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI"/></a>
  <img src="https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue" alt="Python 3.10 to 3.13"/>
  <img src="https://img.shields.io/badge/typed-pyright-informational" alt="Type-checked with pyright"/>
  <a href="https://github.com/GiulioDER/cca-audit/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-MIT-lightgrey" alt="MIT license"/></a>
</p>

# CCA-Audit

AI code review for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and Codex that proves each finding before it fixes it.

## Why

- AI reviewers return plausible findings and leave you to sort out the real ones.
- CCA sorts them first: no finding reaches the fix plan until it is checked against the code.
- No commit goes through until every fix is checked for new bugs.
- A check that could not run never looks like a check that passed.

## How

Eleven specialised auditors read the diff in parallel, each in its own scope.

- **Prove.** A tool settles a finding where one can (`pyright`, `tsc`, `clippy`, `semgrep`, `pytest`, `hypothesis`).
- **Challenge.** Where no tool can, adversarial review decides, and it may not overturn a tool verdict.
- **Fix, one bug at a time.** Only the findings that survived are fixed, each P1 and P2 in its own run, commit and pull request.
- **Audit the fix.** The fix hunks are audited in turn, so a run does not commit a bug of its own.
- **Map.** Every changed hunk must trace to a finding, or it is flagged as scope creep.
- **Red proof.** Each fix is reverted and its test must fail; a test that passes on the old code is tautological.
- **Review.** The architect gate needs a fix for every finding and a finding for every edit.
- **Commit.** A guard refuses `git commit` until the run is complete and the architect reads `APPROVED`.
- **Tier.** Risk picks it: money, auth and numeric code always get the full adversarial path.

<p align="center">
  <a href="https://github.com/GiulioDER/cca-audit/blob/master/docs/diagrams/README.md">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GiulioDER/cca-audit/master/docs/diagrams/cca-overview-dark.png">
      <img src="https://raw.githubusercontent.com/GiulioDER/cca-audit/master/docs/diagrams/cca-overview-light.png" alt="CCA-Audit architecture: two entry points, scope and tier selection, parallel auditors briefed by RE-call memory, consolidation, verification backed by deterministic settlers, the fix, fix audit and prove loop, the architect gate, and the pipeline guard reading the recorded run state" width="100%">
    </picture>
  </a>
</p>

## Results on code I did not write

- **SciPy:** `signal.decimate` crashed on filters with complex zeros; fixed in [scipy/scipy#25654](https://github.com/scipy/scipy/pull/25654), merged.
- **Polymarket py-sdk:** prices off the tick grid were signed, then rejected; [reported](https://github.com/Polymarket/py-sdk/issues/162), [fixed](https://github.com/Polymarket/py-sdk/pull/181) by the maintainers.
- **Itself:** CI had silently skipped about 25 tests on every Python version ([PR #22](https://github.com/GiulioDER/cca-audit/pull/22)).

## Memory across audits

- **Why:** a bug already fixed near the changed code should reach the auditors, and a rejected false alarm should not be argued again.
- **How:** [RE-call](https://github.com/GiulioDER/RE-call) keeps what runs settled, matched to code by file, symbol and code hash.
- A known false alarm is marked `PRIOR_FP` with its citation, never dropped; a high-stakes finding is never suppressed.
- Fixes enter an append only ledger in `~/.claude/cca-bugs/` once their pull request merges.
- Optional: without a `recall-cca` server, audits run as before; a hunt never reads memory from your own projects.
- Not established: whether memory finds more real bugs ([replay record](https://github.com/GiulioDER/cca-audit/blob/master/docs/preregistrations/2026-10-20-prior-bugs-rule-and-noise.md)).

## The auditors

Scopes do not overlap, so findings do not duplicate ([boundaries](https://github.com/GiulioDER/cca-audit/blob/master/docs/auditor-scopes.md)).

**Core** (FAST runs the first three):

| Auditor | Checks |
|---------|--------|
| **Security** | OWASP Top 10, injection, auth, secrets, CVEs |
| **Bug** | null refs, error handling, races, resource leaks |
| **Code Quality** | type safety, duplication, complexity, dead code |
| **Performance** | slow queries, hot paths, memory, pooling |
| **Documentation** | missing docs, comments the new code contradicts |
| **Environment** | config completeness and format |

**Conditional**, dispatched when the diff touches their concern:

| Auditor | Runs when |
|---------|-----------|
| **High-Stakes / Safety** | money, auth, delete or irreversible paths |
| **Numerical / Units** | non-trivial arithmetic |
| **Data-Integrity** | migrations, SQL, schema |
| **Dependency** | a manifest or lockfile changed |
| **Deployability** | deployable code, units or migrations |

Plus the verification agents: **fp-check**, **differential-review** and the read-only **architect-reviewer**.

## Install

```bash
pip install cca-audit
cca-audit install-codex    # Codex: installs the skill; then say "audit+fix" in a task
cca-audit install          # Claude Code: run from the root of the project to audit
cca-audit install-opencode # opencode: /audit-fix with its agents and gate plugin, and /cca-lite
```

- `cca-audit install --print-hook` prints the settings.json fragment for the hooks; they do nothing until you add it.
- The hooks are the commit guard, the Stop guard, and the check that a `Skill` call keeps the arguments of the prompt's `/audit-fix` line.
- Codex reads `references/local.md` beside the installed skill when it exists: put your own instructions for that machine there, since `install-codex` never writes it and keeps it on every upgrade.
- Tests and checks run under the project's own interpreter: `CCA_TARGET_PYTHON`, else its `.venv` or `venv`, else CCA's own.

The deterministic layer needs its tools on `PATH`:

```bash
pip install 'cca-audit[verify]'    # pyright, pytest, hypothesis, mpmath, tree-sitter Rust and TypeScript grammars
pipx install semgrep               # taint; kept apart because semgrep pins unrelated packages
npm install -g typescript@6.0.3    # the compiler for TypeScript claims; needs node
```

- `cargo` and `clippy` come from your Rust toolchain; `[numeric]`, `[rust]` and `[typescript]` install subsets of `[verify]`.
- A missing tool falls back to LLM verification.
- **Without `[numeric]` or `[verify]`, arithmetic findings on high-stakes code cannot be auto-fixed.**
- `python -m cca_checks capabilities --file <source file>` shows what your machine can settle.

## Usage

```
/audit-fix                 # audit and fix uncommitted changes
/audit-fix no-fix          # audit and verify only
/audit-fix p1-only         # fix only critical findings
/audit-fix fast | deep     # override the tier
/audit-fix commit 3        # audit the last 3 commits
/audit-fix files src/app.py
/audit-fix hunt src/       # find existing bugs in code you did not write
/audit-fix hunt src/ bugs  # the same with only the auditors that raise provable bugs
/audit-fix deferred        # gated pass over what the last run deferred, or a no-fix run confirmed
/audit-fix continue        # carry on with the bugs still to fix, or waiting for a pull request
/audit-fix no-pr           # keep every fix a local commit: push nothing
```

In Codex, drop the slash: `audit+fix`, `audit+fix hunt src/`.

| Tier | Selected for | Verification |
|------|--------------|--------------|
| **FAST** | trivial, low-stakes diffs | 3 auditors; P1 findings verified; deterministic fix checks |
| **STANDARD** | normal diffs | all auditors, fix audit, regression diff, red proof |
| **DEEP** | money, auth, numeric, hunt | STANDARD plus 2-of-3 adversarial review |
| **LITE** | `/cca-lite` in opencode only | one agent, no reviewers; the gate settles each CONFIRMED again with the tools and refuses a false positive, every fix needs a red proof ([opencode.md](https://github.com/GiulioDER/cca-audit/blob/master/docs/opencode.md)) |

- P1 and P2 findings are fixed one after another, each with a red to green test and its own architect review; P3 go to the optional deferred pass.
- Before a fix's pull request opens, it is merged with the other open fixes and tested. One that conflicts waits, and `/audit-fix continue` takes it up after the merge.
- Fixes are pushed only where `gh` says you have write permission. Nothing is force pushed, and merging is yours.
- Hunt mode runs the audited repository's tests and imports: run it on third-party code in a sandbox ([Security Policy](https://github.com/GiulioDER/cca-audit/blob/master/SECURITY.md)).

## Limits

- Deterministic coverage: Python, Rust, and TypeScript (`definedness`, `type`, `nullability` only).
- Other languages get LLM review; an uncovered claim returns `UNCERTAIN`, never a wrong tool's verdict.
- The numeric substrate check cannot see a sign or formula error both arithmetics compute alike.
- A crate that does not build gives clippy nothing to check, so it is `UNCERTAIN` everywhere.
- The commit guard reads bash and PowerShell closely, not exactly: a few committing constructs still pass.
- Every limit, with the test that asserts it: [docs/limits.md](https://github.com/GiulioDER/cca-audit/blob/master/docs/limits.md).

## Engineering

| | |
|---|---|
| Tests | 2802 passed, in CI on Python 3.10 to 3.13 |
| Lint and types | `ruff`, `pyright` |
| Design of record | [`docs/v3-design.md`](https://github.com/GiulioDER/cca-audit/blob/master/docs/v3-design.md) |

## Documentation

- [Documentation map](https://github.com/GiulioDER/cca-audit/blob/master/docs/README.md): pipeline, auditor scopes, configuration, extension, design evidence
- [Changelog](https://github.com/GiulioDER/cca-audit/blob/master/CHANGELOG.md) · [Contributing](https://github.com/GiulioDER/cca-audit/blob/master/CONTRIBUTING.md)
- Articles: [Fluency isn't evidence](https://github.com/GiulioDER/cca-audit/blob/master/docs/blog-fluency-isnt-evidence.md) · [Why AI code review hallucinates](https://github.com/GiulioDER/cca-audit/blob/master/docs/blog-why-ai-review-hallucinates.md) · [Your AI code reviewer's benchmark is memorized](https://github.com/GiulioDER/cca-audit/blob/master/docs/blog-benchmark-memorization-gap.md)

## Acknowledgements

The substrate-differential check in [`cca_checks/substrate.py`](https://github.com/GiulioDER/cca-audit/blob/master/cca_checks/substrate.py) began as a suggestion from Erik Hill ([@egnaro9](https://github.com/egnaro9)): run one numeric rule under two arithmetics and let them disagree. The idea is his; the implementation is mine.

## License

[MIT](https://github.com/GiulioDER/cca-audit/blob/master/LICENSE)
