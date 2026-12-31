# Feature map

From a feature to the module that implements it, the document that describes it and the test that
exercises it. Find the feature in the first tables, then its module under [Modules](#modules).
`tests/test_feature_map.py` reads the inventory from the code and fails when an item has no row or a
row is no longer true. Where a checker is blind is in [limits.md](limits.md); why it is built this
way is in [v3-design.md](v3-design.md).

When you add an item, add its row in the same change. For a module the failing test prints the row to
write.

Module names are relative to `cca_checks`, as in [architecture_layers.toml](architecture_layers.toml):
`bugs.store` is `cca_checks/bugs/store.py`, and a package such as `languages` is its `__init__.py`.

## When a test uses a module

A test file uses a module when its code, docstrings and comments apart, does one of these:

- imports the module, or a name from it, anywhere in the file;
- starts it in a subprocess, with `-m` and its name side by side in an argument list; `-m cca_checks`
  starts `__main__`;
- names its file in a string, for the modules that run by path: the standalone ones and those under
  `plugin/tools/`.

A test that reaches the module through one other module is written `test` via `module`: the test must
use that module, and that module must use the one in the row. In a row with several modules or tests,
each test uses one of the modules and each module is used by one of the tests. A module that no test
uses says `none:` and why.

The rule shows that a test reaches the module, not that it tests it well.

## Commands of `cca-audit`

The installer on PATH after `pip install cca-audit` (`cca_checks/plugin/cli.py`).

| Command | What it does | Module | Document | Test |
|---|---|---|---|---|
| `install` | copies the agents, commands, tools and hooks into `<target>/.claude/`; `--print-hook` prints the settings fragment that arms the hooks | `plugin.installer` | `README.md` | `tests/test_plugin_install.py` via `plugin` |
| `install-codex` | installs the audit+fix skill, the auditor prompts and the helpers for Codex | `plugin.installer` | `README.md` | `tests/test_plugin_cli.py` via `plugin.cli` |
| `install-opencode` | installs `/audit-fix`, `/cca-lite` and the gate plugin for opencode | `plugin.installer` | `docs/opencode.md` | `tests/test_opencode_gate.py` |

## Commands of `python -m cca_checks`

The deterministic layer and the pipeline's recorder. `__main__` parses every command.

| Command | What it does | Module | Document | Test |
|---|---|---|---|---|
| `check` | settles one claim with the checker for its claim type and prints the verdict as JSON | `__main__`, `settle` | `cca_checks/plugin/agents/cca-fp-check.md` | `tests/test_cli.py` |
| `definedness` | the same as `check --claim-type definedness`; kept because a copied `cca-fp-check.md` can be older than the installed package | `__main__`, `settle` | this page | `tests/test_cli.py` |
| `repro` | runs a generated reproduction test for a finding, Python or Rust | `__main__`, `settle`, `repro_runner`, `cargo_repro` | `cca_checks/plugin/agents/cca-fp-check.md` | `tests/test_cli.py`, `tests/test_repro_runner.py`, `tests/test_cargo_repro.py` |
| `numeric` | settles a numeric claim by running the properties the auditor declared | `__main__`, `property_check` | `docs/v3-design.md` | `tests/test_cli.py`, `tests/test_property_check.py` |
| `capabilities` | says which claim types can be settled about a file on this machine | `__main__`, `languages` | `docs/configuration.md` | `tests/test_capabilities.py` |
| `domains` | computes the Step 0.5 domain flags, with the hit behind each | `domains` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_domains.py` |
| `bugs` | the ledger of bugs CCA fixed across projects, and the prior bugs brief for L1 | `bugs.__main__` | `docs/local-auditor-memory.md` | `tests/test_bugs_prior_cli.py` |
| `pipeline` | opens, records and closes a run, and works its fix queue | `pipeline_cli` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_cli.py` via `__main__` |
| `qwen-tests` | bounded remote test runs and signed proof receipts | `qwen_tests` | `docs/qwen-tests.md` | `tests/test_qwen_tests.py` |
| `fixaudit` | the fix audit layer L5.4: `check`, `journal`, `record` | `fixaudit_record` | `docs/configuration.md` | `tests/test_fixaudit_record.py` |
| `scorecard` | the Step 2.6 precision scorecard | `plugin.tools.cca_scorecard` | `cca_checks/plugin/tools/README.md` | `cca_checks/plugin/tools/test_cca_scorecard.py` |
| `tautology` | the Step 5.6 red-state proof | `plugin.tools.cca_tautology_check` | `cca_checks/plugin/tools/README.md` | `cca_checks/plugin/tools/test_cca_tautology_check.py` |

## Claim types

What `check --claim-type` accepts. Each language backend under `cca_checks/languages/` declares
which of these it settles; any other pair returns `UNCERTAIN`.

| Claim type | What it settles | Module | Document | Test |
|---|---|---|---|---|
| `definedness` | a name used where it is not defined (pyright, tsc) | `pyright_check`, `tsc_check` | `docs/v3-design.md` | `tests/test_pyright_check.py`, `tests/test_tsc_verdict.py` |
| `type` | a value of the wrong type (pyright, tsc) | `pyright_check`, `tsc_check` | `docs/v3-design.md` | `tests/test_pyright_check.py`, `tests/test_tsc_verdict.py` |
| `nullability` | a possibly None or undefined value used as if present (pyright, tsc) | `pyright_check`, `tsc_check` | `docs/v3-design.md` | `tests/test_pyright_check.py`, `tests/test_tsc_verdict.py` |
| `taint` | untrusted input reaching a sink (semgrep) | `semgrep_check` | `docs/v3-design.md` | `tests/test_semgrep_check.py` |
| `clock_leak` | a wall-clock read beside an injected time parameter left unused (`ast` for Python, tree-sitter for Rust) | `clock_check`, `languages.rust` | `docs/v3-design.md` | `tests/test_clock_check.py`, `tests/test_clock_check_rust.py` |
| `panic_path` | a Rust path that can panic (clippy) | `clippy_check` | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `overflow` | Rust arithmetic that can overflow (clippy) | `clippy_check` | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `error_swallow` | a Rust error discarded without handling (clippy) | `clippy_check` | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `unsafe_op` | a Rust `unsafe` operation (clippy) | `clippy_check` | `docs/v3-design.md` | `tests/test_clippy_check.py` |

## Auditors

The agent prompts under `cca_checks/plugin/agents/`, one file each, named as in the first column.
`docs/auditor-scopes.md` gives each L1 auditor's scope as a column of its matrix.

| Auditor | Role | Document | Test |
|---|---|---|---|
| `cca-bug-auditor` | L1: runtime bugs | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-code-auditor` | L1: code quality | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-security-auditor` | L1: security, the single authority on it | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-perf-auditor` | L1: performance | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-doc-auditor` | L1: documentation | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-env-validator` | L1: environment configuration | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-dep-auditor` | L1: dependencies | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-numeric-auditor` | L1, conditional: units, signs and scaling | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-deploy-auditor` | L1, conditional: deployability | `docs/auditor-scopes.md` | `tests/test_l1_auditor_prose.py` |
| `cca-fp-check` | L2.5: verifies each finding, through `check` where a checker exists | `docs/pipeline-diagram.md` | `tests/test_pipeline_prose.py` |
| `cca-fix-planner` | L3: the fix plan | `docs/pipeline-diagram.md` | `tests/test_pipeline_prose.py` |
| `cca-fixer` | L4: applies one fix; the only agent the guard lets edit the code under an open run | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_fixer_guard.py` |
| `cca-differential-review` | L5.5: the regression diff | `docs/pipeline-diagram.md` | `tests/test_differential_review_prose.py` |
| `cca-architect-reviewer` | L6: the architect gate | `docs/pipeline-diagram.md` | `tests/test_fixaudit_prose.py` |

## Pipeline layers

The layers of a run, in order. Agents do most of the work; the module is the code that checks or
records it. `run_record` records every layer, and `plugin.hooks.cca_gate_core` decides which
layers a run owes. Their contract table is at the top of `cca_checks/plugin/commands/audit-fix.md`,
and [opencode.md](opencode.md) says what the LITE tier owes.

| Layer | What it does | Module | Document | Test |
|---|---|---|---|---|
| `L0.4` | target viability, hunt mode only | `plugin.hooks.cca_gate_core` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_gate_core.py` |
| `L1` | the parallel auditors | `run_record`, `run_brief`, `dispatch_receipts` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_l1_prior_brief_gate.py`, `tests/test_codex_dispatch_receipts.py` |
| `L2` | consolidate and deduplicate | `run_record`, `layer_checks`, `layer_outputs` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_lite_tier.py`, `tests/test_layer_outputs.py`, `tests/test_l2_places.py` via `pipeline_state`, `tests/test_path_containment_tier.py` |
| `L2.5` | verify findings | `run_record`, `layer_checks`, `false_positives`, `checkpoint_gate`, `layer_outputs` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_fp_pipeline.py` via `run_record`, `tests/test_layer_outputs.py`, `tests/test_checkpoint_again.py`, `tests/test_deferral_refusal.py`, `tests/test_start_tree.py`, `tests/test_ledger_corrections.py` |
| `L2.6` | the auditor scorecard, STANDARD and DEEP | `plugin.tools.cca_scorecard`, `plugin.hooks.cca_gate_core` | `cca_checks/plugin/commands/audit-fix.md` | `cca_checks/plugin/tools/test_cca_scorecard.py`, `tests/test_gate_core.py` |
| `L3` | the fix plan: P1 and P2 queued for a fix run each, P3 deferred | `run_record`, `layer_checks`, `fix_queue`, `deferred` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_lite_tier.py`, `tests/test_fix_queue.py`, `tests/test_deferred.py`, `tests/test_no_fix_plan.py`, `tests/test_start_tree.py` |
| `L4` | implement the fix: one finding in a fix run, the P3 findings together in a deferred run; a planned finding is fixed or declared parked | `run_record`, `fix_runs`, `layer_checks`, `plan_answer` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_fix_runs.py`, `tests/test_l4_plan.py`, `tests/test_l4_mixed_entries.py`, `tests/test_l4_finding_id.py` |
| `L5` | re-verify | `run_record`, `plugin.hooks.cca_gate_core` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_gate_core.py` |
| `L5.4` | the fix audit | `fixaudit`, `fixaudit_record` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_fixaudit_checks.py`, `tests/test_fixaudit_record.py` |
| `L5.5` | the regression diff, STANDARD and DEEP | `plugin.hooks.cca_pipeline_guard`, `plugin.hooks.cca_gate_core` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_guard.py` |
| `L5.6` | the red-state proof, STANDARD, DEEP and LITE | `plugin.tools.cca_tautology_check`, `owed_proofs`, `proof_evidence`, `run_record` | `cca_checks/plugin/commands/audit-fix.md` | `cca_checks/plugin/tools/test_cca_tautology_check.py`, `tests/test_path_containment_proof.py`, `tests/test_pipeline_state.py`, `tests/test_code_fix_proofs.py` via `plugin.tools.cca_tautology_check` |
| `L6` | the architect gate; not owed on LITE | `run_record`, `false_positives`, `plugin.hooks.cca_pipeline_guard` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py`, `tests/test_fp_pipeline.py` via `run_record`, `tests/test_pipeline_guard.py` |

## Hooks

What `cca-audit install --print-hook` prints, by event and tool. The scripts are under
`cca_checks/plugin/hooks/` and take their rules from `plugin.hooks.cca_gate_core`. In opencode,
`plugin.opencode.cca_opencode_gate` hands the same events to the same scripts, the `Skill` check
apart ([opencode.md](opencode.md)).

| Hook | What it refuses | Module | Document | Test |
|---|---|---|---|---|
| `PreToolUse Bash, PowerShell` | a `git commit` while the run owes a layer | `plugin.hooks.cca_pipeline_guard` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_guard.py` |
| `PreToolUse Edit, Write, MultiEdit, NotebookEdit` | an edit of the code under an open run by any agent but the fixer | `plugin.hooks.cca_pipeline_guard` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_fixer_guard.py` |
| `PreToolUse Agent` | an L1 auditor launched without the brief | `plugin.hooks.cca_pipeline_guard` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_l1_dispatch_brief.py` |
| `PreToolUse Skill` | `/audit-fix` started with other arguments than the prompt's | `plugin.hooks.cca_pipeline_guard` | `README.md` | `tests/test_audit_fix_args_guard.py` |
| `Stop` | ending the turn with a run open or its fix queue unfinished, three times at most | `plugin.hooks.cca_stop_guard` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_stop_guard.py` |

## Environment knobs

What each knob sets, and its default, is in the document its row names, for most of them
["Environment knobs" in configuration.md](configuration.md#environment-knobs). This table says which
module reads it. The document and the test must name the knob.

| Knob | Module | Document | Test |
|---|---|---|---|
| `CCA_BUGS_DIR` | `bugs.store` | `docs/local-auditor-memory.md` | `tests/test_bugs_store.py` |
| `CCA_BUGS_OWNERS` | `bugs.github` | `docs/configuration.md` | `tests/test_bugs_github.py` |
| `CCA_CLOCK_STRONG_PARAMS` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_CLOCK_WEAK_PARAMS` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_DISTILL_MODEL` | `bugs.distill` | `docs/configuration.md` | `tests/test_lessons.py` |
| `CCA_MAX_EXAMPLES` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_MEMORY_HOLDOUT` | `bugs.holdout` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_memory_holdout.py` |
| `CCA_PRIOR_FP` | `bugs.match_fp` | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_match_fp.py` |
| `CCA_RECALL_ROOT` | `bugs.local_brief`, `bugs.recover_git_anchors` | `docs/local-auditor-memory.md` | `tests/test_local_auditor_brief.py` |
| `CCA_REMOTE_SEMGREP` | `remote` | `docs/configuration.md` | `tests/test_remote_client.py` |
| `CCA_RUN_REGISTRY` | `plugin.hooks.cca_gate_core` | `docs/configuration.md` | `tests/test_run_registry.py` |
| `CCA_RUST_TIMEOUT_S` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_SUBSTRATE_DPS` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_SUBSTRATE_TOL` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_TARGET_PYTHON` | `interpreter` | `docs/configuration.md` | `tests/test_target_interpreter.py` |
| `CCA_TIMEOUT_S` | `config` | `docs/configuration.md` | `tests/test_config.py` |
| `CCA_TS_TIMEOUT_S` | `config` | `docs/configuration.md` | `tests/test_config.py` |

## Repository gates

The scripts that check this repository itself. "The gates" in `AGENTS.md` lists the other tools
`scripts/check.py` runs, and what CI adds.

| Gate | What it refuses | Document | Test |
|---|---|---|---|
| `scripts/check.py` | a fast gate that failed or whose tool is not installed; it runs them all | `AGENTS.md` | `tests/test_gates.py` |
| `scripts/check_dead_code.py` | code that nothing in the repository uses | `AGENTS.md` | `tests/test_gates.py` |
| `scripts/check_docs.py` | a broken link, a path not in the tree, a record without its banner, a new dash | `AGENTS.md` | `tests/test_check_docs.py` |
| `scripts/check_layers.py` | an import that points up, a cycle, a module without a rank | `docs/architecture.md` | `tests/test_architecture_layers.py` |
| `scripts/check_size.py` | a module, function or complexity over its limit | `AGENTS.md` | `tests/test_code_size.py` |
| `scripts/check_skips.py` | a skipped test that is not listed for the system, or a listed one that ran | `CONTRIBUTING.md` | `tests/test_gates.py` |

The map itself is checked by `tests/test_feature_map.py`.

## Modules

Every module of `cca_checks`, in alphabetical order. The layer is the one
[architecture_layers.toml](architecture_layers.toml) gives it, or `Standalone`.

| Module | Layer | What it does | Test |
|---|---|---|---|
| `__main__` | Command lines | the `python -m cca_checks` commands | `tests/test_cli.py` |
| `bugs` | Foundation | the package of the bug ledger | none: it holds a docstring only |
| `bugs.__main__` | Command lines | the `bugs` commands | `tests/test_bugs_prior_cli.py` |
| `bugs.anchor_log` | Bug ledger | recovered anchors, stored beside the ledger | `tests/test_anchor_recovery.py` |
| `bugs.anchors` | Bug ledger | code anchors: the key that joins a ledger row to the code it describes | `tests/test_bug_anchors.py` |
| `bugs.archive_io` | Foundation | bounded reads of local archives, links refused | `tests/test_archive_io_refusals.py` |
| `bugs.backfill` | Bug ledger | rebuilds the historical rows from landed fix commits | `tests/test_bugs_backfill.py` |
| `bugs.caused_by` | Bug ledger | which earlier CCA fix introduced the lines a fix changed | `tests/test_caused_by.py` |
| `bugs.class_log` | Bug ledger | back-filled defect classes, stored beside the ledger | `tests/test_class_log.py` |
| `bugs.distill` | Bug ledger | lesson proposals from groups of related bugs | `tests/test_lessons.py` |
| `bugs.envelope` | Foundation | reads a saved `recall_records` answer | `tests/test_prior_records.py` |
| `bugs.forward` | Bug ledger | ledger rows for a captured run whose pull request merged | `tests/test_bugs_forward.py` |
| `bugs.fp_records` | Bug ledger | false positive records, written at `pipeline close` | `tests/test_fp_pipeline.py` |
| `bugs.github` | Bug ledger | whether the pull request holding a run's commit merged | `tests/test_bugs_github.py` |
| `bugs.gitread` | Bug ledger | finds the landed fix commits in a set of clones | `tests/test_bugs_gitread.py` |
| `bugs.holdout` | Run steps | the memory holdout: runs audited without the prior bugs brief | `tests/test_memory_holdout.py` |
| `bugs.ledgers` | Bug ledger | reads the scorecard ledgers and proof files, and matches a run to a commit | `tests/test_bugs_ledgers.py` |
| `bugs.lessons` | Bug ledger | accepts and retracts lessons | `tests/test_lessons.py` |
| `bugs.local_brief` | Bug ledger | the local auditor brief, through the installed RE-call reader | `tests/test_local_auditor_brief.py` |
| `bugs.match_fp` | Bug ledger | matches new findings to earlier false positives, between L2 and L2.5 | `tests/test_match_fp.py` |
| `bugs.model` | Bug ledger | the ledger row, its tier and its memo | `tests/test_bugs_model.py` |
| `bugs.parse` | Foundation | reads a fix commit message into one bullet per finding | `tests/test_bugs_parse.py` |
| `bugs.pending` | Bug ledger | keeps a closed run until its pull request merges | `tests/test_bugs_pending.py` |
| `bugs.prior` | Bug ledger | selects, ranks and renders the bugs already fixed in a set of files | `tests/test_bugs_prior.py` |
| `bugs.query_anchors` | Bug ledger | the anchors a `recall_records` query sends | `tests/test_match_fp.py` |
| `bugs.records` | Bug ledger | the record format CCA writes and RE-call returns | `tests/test_bug_records_roundtrip.py` |
| `bugs.recover_anchors` | Bug ledger | recovers anchors from archived runs and git objects | `tests/test_anchor_recovery.py` |
| `bugs.recover_git_anchors` | Bug ledger | recovers a finding's file from its own commit bullet | `tests/test_git_anchor_recovery.py` |
| `bugs.relink` | Bug ledger | links a run to the squash merge that carries its commit's message | `tests/test_bugs_relink.py` |
| `bugs.resolve` | Bug ledger | writes a pending run's bugs once its pull request merged | `tests/test_bugs_resolve.py` |
| `bugs.roundtrip` | Bug ledger | checks every ledger row against what RE-call serves | `tests/test_roundtrip_check.py` via `bugs.__main__` |
| `bugs.run_facts` | Bug ledger | the anchors and causes computed from the checkout when a run is captured | `tests/test_caused_by.py` |
| `bugs.stats` | Bug ledger | counts over the ledger | `tests/test_bugs_stats.py` |
| `bugs.store` | Bug ledger | appends rows to the ledger and writes one memo per row | `tests/test_bugs_store.py` |
| `bugs.unlinked` | Bug ledger | records a pending run's fixes when no pull request is found | `tests/test_bugs_unlinked.py` |
| `cargo_repro` | Checkers | confirms a Rust claim by running a generated test | `tests/test_cargo_repro.py`, `tests/test_cargo_workspace.py` |
| `cargo_workspace` | Checkers | where cargo may put its own files, so that git does not see them | `tests/test_cargo_workspace.py` |
| `cca_checks` | Foundation | the package itself | none: the file is empty |
| `checkpoint_gate` | Run state | the finding checks saved once L2 is recorded, and their gate at L2.5 | `tests/test_checkpoint_again.py`, `tests/test_pipeline_cli.py` via `run_record` |
| `claim` | Foundation | the claim and verdict types | `tests/test_claim.py` |
| `clippy_check` | Checkers | settles Rust claims from clippy | `tests/test_clippy_check.py` |
| `clock_check` | Checkers | settles `clock_leak` for Python | `tests/test_clock_check.py` |
| `config` | Foundation | the checkers' environment knobs, with their defaults | `tests/test_config.py` |
| `deferred` | Run state | which findings a closed run deferred, and whether a second pass is worth it | `tests/test_deferred.py` |
| `deferred_offer` | Run state | what a closed run deferred, and whether a second pass is offered | `tests/test_pipeline_state.py` |
| `dispatch_receipts` | Run steps | receipts that bind an L1 dispatch in Codex to its checked prompt | `tests/test_codex_dispatch_receipts.py` |
| `disposition_ledger` | Foundation | which rows of the disposition ledger a later correction withdrew | `tests/test_ledger_corrections.py` |
| `domains` | Foundation | the Step 0.5 domain flags | `tests/test_domains.py` |
| `false_positives` | Run state | what a run may say about a false positive, at L2.5 and at L6 | `tests/test_fp_pipeline.py` via `run_record` |
| `fix_queue` | Foundation | the fix queue file and its rules | `tests/test_fix_queue.py` |
| `fix_runs` | Run steps | the run of one queued finding, `--mode FIX` | `tests/test_fix_runs.py` |
| `fixaudit` | Run steps | the checks of L5.4 over the code the fixes changed | `tests/test_fixaudit_checks.py` |
| `fixaudit_record` | Run steps | the `fixaudit` commands, the repair journal and the verdict ledger | `tests/test_fixaudit_record.py` |
| `hypo` | Checkers | the fixed Hypothesis settings of generated property files | none: only generated property files import it; `tests/acceptance/test_numeric_suite.py` runs some |
| `interpreter` | Foundation | which Python runs the audited project's tests | `tests/test_target_interpreter.py` via `repro_runner` |
| `landing` | Run state | where a fix lands: its own branch and pull request, or the audited branch | `tests/test_landing.py` |
| `languages` | Languages | picks the backend for a file | `tests/test_language_registry.py` |
| `languages.base` | Languages | what a backend must supply | `tests/test_language_registry.py` via `languages` |
| `languages.python` | Languages | the Python backend | `tests/test_language_guard.py` |
| `languages.rust` | Languages | the Rust backend, and `clock_leak` for Rust | `tests/test_clock_check_rust.py` |
| `languages.typescript` | Languages | the TypeScript backend and its function spans | `tests/test_typescript_backend.py` |
| `layer_checks` | Run state | what a layer's counts and its work file must agree with | `tests/test_lite_tier.py` |
| `layer_outputs` | Foundation | the shape of the work files the layers store | `tests/test_layer_outputs.py` |
| `merge_check` | Run steps | tests a fix merged with the other open ones | `tests/test_merge_check.py` |
| `owed_proofs` | Run steps | which proofs the open run still owes before L5.6 is recorded | `tests/test_code_fix_proofs.py` via `plugin.tools.cca_tautology_check` |
| `pipeline_cli` | Command lines | the `pipeline` commands | `tests/test_pipeline_cli.py` via `__main__` |
| `pipeline_state` | Run state | the state of a run: what is recorded, owed and stale | `tests/test_pipeline_state.py` |
| `plan_answer` | Run state | whether L4 fixes or declares parked each finding L3 planned | `tests/test_l4_plan.py` |
| `plugin` | Command lines | the installers' public names | `tests/test_plugin_install.py` |
| `plugin.cli` | Command lines | the `cca-audit` commands | `tests/test_plugin_cli.py` |
| `plugin.hooks.cca_gate_core` | Standalone | the rules both hooks and `pipeline_state` share | `tests/test_gate_core.py` |
| `plugin.hooks.cca_guard_bash` | Standalone | the commit guard's bash parser and its scan for separators | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_paths` | Standalone | the directories a word of a command names, pathname expansion included | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_powershell` | Standalone | the commit guard's PowerShell reader | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_programs` | Standalone | what a command line runs: `git commit`, `env`, a nested shell | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_shell` | Standalone | the variables of the walked shell, and what a word expands to | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_walk` | Standalone | finds the directory of each commit in a command | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_guard_words` | Standalone | the shell word, and the limits the readers share | `tests/test_guard_parts.py` |
| `plugin.hooks.cca_pipeline_guard` | Standalone | the PreToolUse hook: commits, edits, launches and Skill calls | `tests/test_pipeline_guard.py` |
| `plugin.hooks.cca_stop_guard` | Standalone | the Stop hook | `tests/test_stop_guard.py` |
| `plugin.installer` | Foundation | installs CCA for Claude Code, Codex and opencode | `tests/test_plugin_install.py` via `plugin` |
| `plugin.opencode.cca_opencode_gate` | Standalone | hands opencode's events to the hooks | `tests/test_opencode_gate.py` |
| `plugin.tools.cca_scorecard` | Run steps | the precision of each auditor, L2.6 | `cca_checks/plugin/tools/test_cca_scorecard.py` |
| `plugin.tools.cca_tautology_check` | Run steps | the red-state proof, L5.6 | `cca_checks/plugin/tools/test_cca_tautology_check.py` |
| `plugin.tools.test_cca_scorecard` | Run steps | the scorecard's tests | `cca_checks/plugin/tools/test_cca_scorecard.py` |
| `plugin.tools.test_cca_tautology_check` | Run steps | the red-state proof's tests | `cca_checks/plugin/tools/test_cca_tautology_check.py` |
| `proof_evidence` | Run steps | the test a proof names, and what a `path-containment` proof observed | `tests/test_path_containment_proof.py` |
| `properties` | Checkers | the property assertions a numeric claim declares | `tests/test_properties.py` |
| `property_check` | Checkers | settles a numeric claim by running its properties | `tests/test_property_check.py` |
| `pyright_check` | Checkers | settles Python claims from pyright | `tests/test_pyright_check.py` |
| `pyright_pilot` | Run steps | the advisory pyright comparison of two trees | `tests/test_pyright_pilot.py` |
| `queue_steps` | Run steps | the `pipeline queue` commands: land a fix, continue a queue | `tests/test_queue_steps.py` |
| `qwen_tests` | Run steps | remote test runs and their signed receipts | `tests/test_qwen_tests.py` |
| `remote` | Checkers | runs semgrep on a configured remote host | `tests/test_remote_client.py` |
| `remote.runner` | Foundation | the program that host runs | `tests/test_remote_runner.py` |
| `repro_runner` | Checkers | confirms a Python claim by running a generated test | `tests/test_repro_runner.py` |
| `run_brief` | Run steps | the prior bugs brief of a run: its gate at L1 and what it listed | `tests/test_l1_prior_brief_gate.py` |
| `run_close` | Run steps | closes or aborts a run, and writes its summary and fix queue | `tests/test_pipeline_state.py` |
| `run_pause` | Run state | pauses a run and resumes it | `tests/test_pipeline_state.py` |
| `run_record` | Run steps | records a layer: the order of its checks and writes | `tests/test_pipeline_state.py` |
| `run_start` | Run steps | opens a run | `tests/test_pipeline_state.py` |
| `scope` | Checkers | a file's language, and the lines that enclose a claim | `tests/test_scope.py` |
| `semgrep_check` | Checkers | settles `taint` from semgrep | `tests/test_semgrep_check.py` |
| `settle` | Languages | picks the checker for a claim, or the runner for a repro test | `tests/test_cli.py` |
| `substrate` | Checkers | compares a numeric result with a high precision reference | `tests/test_substrate.py` |
| `toolpath` | Foundation | finds an analyzer outside the audited tree | `tests/test_toolpath.py` |
| `treesitter` | Foundation | loads the grammars, parses, and finds enclosing spans | `tests/test_treesitter.py` |
| `tsc_check` | Checkers | settles TypeScript claims from the compiler | `tests/test_tsc_verdict.py` |
| `violation` | Foundation | the exception a violated property raises | `tests/test_properties.py` via `properties` |
