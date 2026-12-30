# Working in this repository

CCA-Audit is a multi-agent code audit for Claude Code and Codex in which no unverified finding
enters the fix plan. The Python package `cca_checks` is its deterministic layer: it settles claims
with real tools (pyright, semgrep, clippy, tsc, `ast`), records every layer of an `/audit-fix` run,
and ships the agent prompts, the command and the installer. This file is for anyone, human or
agent, about to change it.

## Before coding and before the first PR

Write a short implementer brief in the task record before editing. Say where the change
applies, the invariant it must hold, and how to verify the affected entry points and supported
variants. Include the relevant refusal, interruption, or retry cases. If a check comes from
RE-call evidence, keep its source and stated memo scope. State where the rule holds before
naming an exception.

Before opening the first PR, compare that brief with the candidate commit and its target
diff. Revisit routes brought in by the diff and record the observed result for each applicable
check. Mark the PR checklist from that record. For a CCA repair, use the fix plan and the
verified repair evidence to do the same check before publishing the branch.

## Where things live

| Path | What it holds |
|---|---|
| `cca_checks/` | the package: one module per checker (`pyright_check.py`, `semgrep_check.py`, `clippy_check.py`, `clock_check.py`, `tsc_check.py`), the claim schema (`claim.py`), the environment knobs (`config.py`), the pipeline gate (`pipeline_state.py`, the `run_*.py` steps that change it and `pipeline_cli.py`) and the fix audit (`fixaudit.py`, `fixaudit_record.py`) |
| `cca_checks/languages/` | one backend per language; a backend declares its file extensions and the claim types it settles |
| `cca_checks/bugs/` | the cross-project ledger of the bugs CCA fixed, and the prior bugs brief for the auditors |
| `cca_checks/plugin/` | what the installer copies: the agent prompts (`agents/`), the `/audit-fix` command (`commands/`), the hooks, the tools and the Codex skills |
| `tests/` | the pytest suite; `tests/acceptance/` drives pyright, semgrep and tsc end to end |
| `docs/` | the documents, in three kinds (below) |
| `benchmarks/` | the benchmark harness and its results |

[`docs/feature-map.md`](docs/feature-map.md) names the module, the document and the test for
every command, claim type, pipeline layer, hook and environment knob, and lists every module with
its layer and its test. Start there to find what implements, describes and tests the thing you are
changing.

## Imports point down

Every module of `cca_checks` has a rank in `docs/architecture_layers.toml`. A module imports its own
rank or a lower one, never a higher one, and no imports form a cycle. An import inside a function
counts. A new module needs a rank, and no exception may be added there. The hooks import
the standard library only. Check with `python scripts/check_layers.py`;
[`docs/architecture.md`](docs/architecture.md) says how to place a module and what to do when the
check refuses an import.

## Three kinds of document

- **Live** documents describe the code as it is: `README.md`, `CONTRIBUTING.md`, `SECURITY.md`,
  this file, the files under `docs/` not named below, and the prompts and command under
  `cca_checks/plugin/`. `scripts/check_docs.py` keeps them true: their links resolve, the paths
  they name exist, and their dashes may only fall. When the code changes, the live document that
  describes it changes in the same commit.
- **Records** are true as of their date and are not instructions: `CHANGELOG.md`, the articles
  `docs/blog-*.md`, and the six specs left under `docs/specs/` and `docs/superpowers/specs/`
  because code or evidence cites them. Each opens with a line saying it is a record. Older plans
  and specs were retired; [`docs/retired-records.md`](docs/retired-records.md) prints each from
  git history.
- **Evidence** is frozen: `docs/preregistrations/`, `docs/reports/`, `benchmarks/results/`,
  `tests/fixtures/`. Append a result or a correction under what is there; never edit a prediction
  or a number.

## The standard for a change

A change is ready for a pull request when it does all of these.

1. **A behaviour change comes with a test under `tests/` that was red first.** Run it before the
   fix, or after the fix change the production line back by hand, run it, and restore the line.
   Then write the red proof into the test's docstring: what you mutated or which commit you ran
   against, and the assertion that failed. `tests/test_feature_map.py` and
   `tests/test_bugs_backfill.py` show the form. Write only a failure you saw. If you cannot run
   the test, write no red proof: say in the pull request that the test has not been shown red,
   and the change is not finished until someone has. A red proof nobody observed is worse than
   none, because the next reader trusts it. Do not take the proof with `git stash`: every
   worktree of a clone shares one stash.
2. **A user-visible change gets a `CHANGELOG.md` entry** under `## [Unreleased]`: a bold sentence
   saying what changed, then a few lines on why and on what a user sees, as the released entries
   below it do.
3. **The live document that describes the behaviour is updated in the same change.** A new
   environment knob gets a row in the table under "Environment knobs" in `docs/configuration.md`.
   A new module, command, claim type, auditor, pipeline layer, hook, environment knob or gate
   script gets a row in `docs/feature-map.md`; for a module, the failing test prints the row.
4. **No note that excuses or defers:** no `TODO`, `FIXME`, `XXX`, `HACK` or "for now". Do the
   work, or leave it out and say so in the pull request.
5. **A suppression marker names its code and its reason** on the same line, as in
   `cca_checks/pipeline_cli.py`: `# noqa: BLE001 (a warning about warnings must not stop a run)`.
   A bare `# noqa`, `# type: ignore` or `# pragma: no cover` is refused.
6. **No dash as punctuation** in anything you add: prose, comments, docstrings, the changelog. Use
   a comma, a colon, a semicolon, parentheses or a full stop. Some older comments in `cca_checks/`
   use ` -- `; do not copy them.
7. **Code stays small.** In `cca_checks/` and `scripts/` a module holds at most 1,000 lines, a
   function 80 lines of its own (its nested functions count separately), and ruff's C901
   complexity stays at 15 or less. Tests are exempt. What was over a limit on 2026-12-29 is
   recorded in `scripts/size_baseline.json` and may only shrink: after shrinking it, run
   `python scripts/check_size.py --lower`. Raising or adding an entry is the owner's decision, by a
   label on the pull request.
8. **Only what the task needs:** no reformatting of code the task does not touch, and no scratch
   files, notes or backups in the tree.

## The gates

Run the first command before every push, and the tests your change touches before you finish. CI
runs both.

```bash
pip install -e ".[dev]"
python scripts/check.py    # every fast gate, about a minute
pytest -q
```

`scripts/check.py` names each gate and its result: lint (ruff), types (pyright), documents
(`scripts/check_docs.py`), dead code (`scripts/check_dead_code.py`), dependencies (deptry),
workflows (zizmor), layers (`scripts/check_layers.py`) and size (`scripts/check_size.py`). A gate
whose tool is not installed did not run, and that fails the command.

CI adds what needs the base branch or a full test run:

- A size baseline that rose since the base branch fails the `checks` job, unless the owner put the
  label `size-rise-approved` on the pull request before its last push.
- The suite on Linux (Python 3.10 to 3.13) and on Windows.
- Branch coverage in the Python 3.13 job, subprocesses included, with a floor in
  `.github/workflows/ci.yml`. Raise the floor when coverage rises; do not lower it.
- The exact set of tests that may skip on each system, in `tests/expected_skips.json`. A test that
  skips without being listed fails CI, and so does a listed test that runs.

`pytest -q` includes `tests/test_check_docs.py`, `tests/test_feature_map.py`,
`tests/test_code_size.py` and `tests/test_architecture_layers.py`, so a stale link, a missing banner,
a new dash, an item missing from the feature map, code over its size limit or an import that points
up fails CI. A test for a
checker that needs semgrep, tsc or cargo skips when the tool is absent, so a green local run
without them is weaker than it looks; `CONTRIBUTING.md` says how to install them.
