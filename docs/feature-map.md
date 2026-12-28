# Feature map

One row for every command, claim type, auditor and pipeline layer the code defines, with the
document that describes it and the test that exercises it. `tests/test_feature_map.py` reads the
inventory from the code and fails when an item has no row, when a row names an item the code no
longer has, or when a row names a file that does not exist. Where a checker is blind is in
[limits.md](limits.md); why it is built this way is in [v3-design.md](v3-design.md).

When you add one of these, add its row in the same change.

## Commands of `cca-audit`

The installer on PATH after `pip install cca-audit` (`cca_checks/plugin/cli.py`).

| Command | What it does | Document | Test |
|---|---|---|---|
| `install` | copies the agents and the `/audit-fix` command into `<target>/.claude/`; `--print-hook` prints the settings fragment that arms the guards | `README.md` | `tests/test_plugin_install.py` |
| `install-codex` | installs the audit+fix skill, the auditor prompts and the helpers into the Codex skills directory | `README.md` | `tests/test_plugin_cli.py` |
| `install-opencode` | installs into an opencode config directory `/audit-fix` (the full pipeline, its agents as subagents, and the `cca-gate` plugin that runs the Claude Code guards) and `/cca-lite`, the single agent command that runs the LITE tier | `docs/opencode.md` | `tests/test_opencode_gate.py` |

## Commands of `python -m cca_checks`

The deterministic layer and the pipeline's recorder (`cca_checks/__main__.py`).

| Command | What it does | Document | Test |
|---|---|---|---|
| `check` | settles one claim with the checker for its claim type and prints the verdict as JSON | `cca_checks/plugin/agents/cca-fp-check.md` | `tests/test_cli.py` |
| `definedness` | the same as `check --claim-type definedness`; kept because a copied `cca-fp-check.md` can be older than the installed package | this page | `tests/test_cli.py` |
| `repro` | runs a generated reproduction test for a finding | `cca_checks/plugin/agents/cca-fp-check.md` | `tests/test_cli.py` |
| `numeric` | settles a numeric claim by running the properties the auditor declared | `docs/v3-design.md` | `tests/test_cli.py` |
| `capabilities` | says which claim types can be settled about a file on this machine | `docs/configuration.md` | `tests/test_capabilities.py` |
| `domains` | computes the Step 0.5 domain flags (`RUN_STAKES`, `RUN_NUM`, `RUN_DAT`, `RUN_DEP`, `RUN_DEPLOY`) from path lists and content patterns, with the hit behind each | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_domains.py` |
| `bugs` | the ledger of bugs CCA fixed across projects, and the prior bugs brief for L1 | `docs/local-auditor-memory.md` | `tests/test_bugs_prior_cli.py` |
| `pipeline` | records and enforces layer progress, including finding checkpoints with `pipeline checkpoint`, the fix run of one queued finding with `pipeline start --mode FIX` and `pipeline end-fix` (`tests/test_fix_runs.py`), and the fix queue with `pipeline queue` (`tests/test_queue_steps.py`) | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_cli.py` |
| `qwen-tests` | bounded remote test runs and signed proof receipts | `docs/qwen-tests.md` | `tests/test_qwen_tests.py` |
| `fixaudit` | the fix audit layer L5.4: `check`, `journal`, `record` | `docs/configuration.md` | `tests/test_fixaudit_record.py` |
| `scorecard` | runs the packaged `cca_scorecard.py`, the Step 2.6 precision scorecard | `cca_checks/plugin/tools/README.md` | `cca_checks/plugin/tools/test_cca_scorecard.py` |
| `tautology` | runs the packaged `cca_tautology_check.py`, the Step 5.6 red-state proof | `cca_checks/plugin/tools/README.md` | `cca_checks/plugin/tools/test_cca_tautology_check.py` |

## Claim types

What `check --claim-type` accepts. Each language backend under `cca_checks/languages/` declares
which of these it settles; any other pair returns `UNCERTAIN`.

| Claim type | What it settles | Document | Test |
|---|---|---|---|
| `definedness` | a name used where it is not defined (pyright, tsc) | `docs/v3-design.md` | `tests/test_pyright_check.py` |
| `type` | a value of the wrong type (pyright, tsc) | `docs/v3-design.md` | `tests/test_pyright_check.py` |
| `nullability` | a possibly None or undefined value used as if present (pyright, tsc) | `docs/v3-design.md` | `tests/test_pyright_check.py` |
| `taint` | untrusted input reaching a sink (semgrep) | `docs/v3-design.md` | `tests/test_semgrep_check.py` |
| `clock_leak` | a wall-clock read beside an injected time parameter left unused (`ast`, tree-sitter) | `docs/v3-design.md` | `tests/test_clock_check.py` |
| `panic_path` | a Rust path that can panic (clippy) | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `overflow` | Rust arithmetic that can overflow (clippy) | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `error_swallow` | a Rust error discarded without handling (clippy) | `docs/v3-design.md` | `tests/test_clippy_check.py` |
| `unsafe_op` | a Rust `unsafe` operation (clippy) | `docs/v3-design.md` | `tests/test_clippy_check.py` |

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

The layers `python -m cca_checks pipeline` records, in order (`cca_checks/pipeline_state.py`). Their
contract table is at the top of `cca_checks/plugin/commands/audit-fix.md`.

| Layer | What it does | Document | Test |
|---|---|---|---|
| `L0.4` | target viability, hunt mode only | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_gate_core.py` |
| `L1` | the parallel auditors | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_l1_prior_brief_gate.py` |
| `L2` | consolidate and deduplicate | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py` |
| `L2.5` | verify findings | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py` |
| `L2.6` | the auditor scorecard, STANDARD and DEEP | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_gate_core.py` |
| `L3` | the fix plan: P1 and P2 queued for a fix run each, P3 deferred | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py` |
| `L4` | implement the fix: one finding in a fix run, the P3 findings together in a deferred run | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py` |
| `L5` | re-verify | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_gate_core.py` |
| `L5.4` | the fix audit | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_fixaudit_record.py` |
| `L5.5` | the regression diff, STANDARD and DEEP | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_guard.py` |
| `L5.6` | the red-state proof, STANDARD, DEEP and LITE: every fix that changes code needs a RED proof whatever its priority (on LITE every fix) | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_state.py` |
| `path-containment` | identity-independent filesystem validation proof, with a separate allowed control and independent review in STANDARD or DEEP | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_path_containment_proof.py` |
| `L6` | the architect gate; not owed on LITE, whose L2.5 verdicts the gate settles again with the tools | `cca_checks/plugin/commands/audit-fix.md` | `tests/test_pipeline_guard.py` |
