# Contributing to CCA-Audit

Thanks for your interest in contributing! This project welcomes contributions of all kinds.

## How to Contribute

### Reporting Issues

- Use GitHub Issues to report bugs or request features
- Include the tier used (`/audit-fix`, or `fast` / `deep` / the `/audit-fix-v2` alias), OS, and reproduction steps

### Pull Requests

1. Fork the repo and create a feature branch (`git checkout -b feat/my-feature`)
2. Make your changes
3. Test your changes (see Testing below)
4. Submit a PR with a clear description

### Adding a Custom Auditor

See [docs/extending.md](docs/extending.md) for the full guide. In short:

1. Create a new agent file following the existing pattern (status block, scope section, checks, output format)
2. Define a **non-overlapping scope**: your auditor should not duplicate checks from existing auditors
3. Add your auditor to the orchestrator's Step 1 parallel launch
4. Update `docs/auditor-scopes.md` with the new scope boundaries

### Code Style

- Agent markdown files: follow the existing structure (frontmatter, status block, scope, checks, output format, execution logging, output verification)

## Testing

The `cca_checks` package has a real test suite. Before opening a PR, run it and the fast gates (lint,
types, documents, dead code, dependencies, workflows):

```bash
pip install -e ".[dev]"
python scripts/check.py
pytest -q
```

Tests that drive `semgrep`, `tsc` or `cargo` **skip when the tool is absent**, so a green local run
without them is weaker than it looks. For the full picture:

```bash
pipx install semgrep
npm install -g typescript@6.0.3
```

and install Rust with its `clippy` component. CI has all of them, and fails when a test skips that
`tests/expected_skips.json` does not list for that system.

CI runs the suite on Linux with Python 3.10 to 3.13, where the 3.13 job also holds a branch coverage
floor, and on Windows. Another job builds the wheel, installs it into a clean
venv and checks the bundled rule files are reachable through `importlib.resources`. That job matters
because tests run against the source tree: a module or data file missing from the wheel is invisible
to `pytest` and only surfaces as an `ImportError` for someone who installed the package.

**A behavioural change to a checker needs a red→green test.** Add it under `tests/`, then show it is
genuinely red: run it before the fix, or after the fix change the production line back by hand,
run it, and restore the line. Record what you changed and the failure it caused in the test's
docstring, as `tests/test_bugs_backfill.py` does, and only a failure you saw: if you could not
run it red, say so in the pull request instead. A test that passes with and without the fix
documents nothing. Do not take the proof with `git stash`: worktrees of one clone share a single
stash, so a pop can take another session's work.

Then, for the end-to-end pipeline: install in a test project and run `/audit-fix no-fix` (or
`/audit-fix deep no-fix`) on a file with known issues, and confirm the findings report is produced
without applying fixes.

### Tunables

`CCA_TIMEOUT_S` (default 120) and `CCA_MAX_EXAMPLES` (default 200) override the external-tool
timeout and the Hypothesis example budget. `CCA_SUBSTRATE_TOL` (default `1e-9`, bounded to
`[1e-15, 1.0]`) and `CCA_SUBSTRATE_DPS` (default 50, floored at 30) tune the `assert_substrate_agrees`
reference-precision check. A malformed value falls back to the default rather than
raising: a checker that refused to start would silently degrade every claim to LLM-only
adjudication.

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
