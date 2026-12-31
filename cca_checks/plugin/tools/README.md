# CCA checkers — statistical filtering + red-state proof

Two checkers the `/audit-fix` pipeline invokes. Both exist because a rule an LLM
applies by re-reading is not a measurement — the same reason the `numeric`
auditor settles arithmetic with a Hypothesis counterexample instead of a second
opinion.

| File | Pipeline step | What it settles |
|------|---------------|-----------------|
| `cca_scorecard.py` | Step 2.6 | Per-`(auditor, category)` precision over a 90-day window. Enforces the `n < 10` guard mechanically. |
| `cca_tautology_check.py` | Step 4 (`snapshot`) + Step 5.6 (`verify`) | Whether each claimed red→green test was *actually red* against the pre-fix code. |

## Why they are here, beside the agents rather than under `cca_checks/`

They ship as **package data, not as importable modules**. `cca_checks` is
imported (`python -m cca_checks ...`); these two are shelled out to *by path*
from the orchestrator prompt, so they must land on disk in `.claude/tools/` as
well as inside the wheel. They sit next to `agents/` and `commands/` because a
wheel can only carry package data, which makes `cca_checks/plugin/` the one
location both `pip install cca-audit` and `claude-code/install.sh` can serve from
— one copy on disk, so the install paths cannot drift.

All three install paths copy them: `install.sh`, `install.ps1`, and
`cca-audit install`.

That they are installed at all is the point. Before 2026-07-24 these files lived
in a different repository and were synced to `~/.claude/tools/` by hand, so
`audit-fix.md` shipped referencing two paths that nothing ever created: Steps 2.6
and 5.6 were "command not found" on every machine except the author's, and the
pipeline reported no scorecard and no red-state proof without ever saying why.
The prompt now resolves `.claude/tools/` first and falls back to
`$HOME/.claude/tools/`, so a project-local install and a global one both work.

**Two parts of `cca_tautology_check.py` are modules of the package**, not files beside it:
`cca_checks/owed_proofs.py` (which proofs the open run still owes) and
`cca_checks/proof_evidence.py` (the test a node id names, and what a path-containment proof
observed). Both are needed only where the tool already needs the package, to read the open run or
to choose the interpreter. The tool stays one file, so an install cannot leave it beside a missing
or older part. `snapshot` runs without the package. When the package cannot load a
module the tool needs, as an older one cannot, the tool stops with exit code 1 and names the import
that failed; it never reads that as "no proof is owed".

`cca_scorecard.py` carries its own copy of the rule that says which ledger rows a correction
withdrew, because it is installed alone; `tests/test_ledger_corrections.py` holds that copy and
`cca_checks/disposition_ledger.py` together.

**Edit here, never in `.claude/tools/`.** The deployed copy is downstream. A
divergent pair is the drift class that left the orchestrator prompt itself
unversioned for a day (see `docs/specs/`).

## Safety properties worth not regressing

**`cca_scorecard.py` is additive-only by construction.** `Report` has no field
able to express a drop/suppress/exclude, and `test_never_emits_a_drop` pins that
— both by scanning the dataclass fields and by feeding it the worst possible cell
(50 straight false positives) and asserting it still only ever *adds* scrutiny.
A rarely-right auditor can still be the only one to catch the one real Critical:
*a suppression rate is not a score.* Routing ships OFF.

**`cca_tautology_check.py` has three verdicts, not two.** `RED` (failed pre-fix
on behaviour) · `TAUTOLOGICAL` (passed pre-fix — proves nothing) · `INCONCLUSIVE`
(ImportError / missing symbol / not collected — never reached the code). The
third matters: pytest counts an exception raised *inside* a test body as
`1 failed`, so exit codes alone cannot tell an `ImportError` from a real
defect-pin. It is deliberately **not** "AssertionError only" — a genuine proof
can fail pre-fix with a domain exception (an injection test failing with
`OperationalError` *is* the defect manifesting); only symbol-resolution failures
mean the test never reached the code under test.

A proof of an `access-control` fix (the run's L2 and L4 say which) has a fourth
verdict, `UNPROVEN`: it stays `RED` only when it declares `--route`,
`--intruder`, `--owner` and `--control`, the refusal test's source names the
route and the intruder, the control's names the route and the owner, and the
control passes before and after the fix. A handler called directly reads
`UNPROVEN`, as does a target with no route harness. Step 5.6 of `audit-fix.md`
has the command.

For `path-containment`, `--containment-control FIX-ID=<nodeid>` pairs an allowed request test with
the excluded request test from `--proof`. Both tests exercise the real entry point under the same
two OS principals and emit the `cca_path_containment` JUnit property before and after the fix.
The excluded request must change from accepted to refused for both users. The allowed request
must keep succeeding for both. Both test files must belong to the fingerprinted checkout. The
receipt preserves the bounded pre-fix assertion text for review. In STANDARD or DEEP, the
architect checks the test-authored observations and the snapshot's pre-fix origin. See Step 5.6
of `audit-fix.md` for the property format and outcomes.

## Run the tests

They are in this directory, not under `tests/`, because they import the modules
as bare siblings (`import cca_scorecard`). `cca_checks/plugin/tools` is listed in
`testpaths`, so a plain `pytest` at the repo root collects them.

```bash
pytest cca_checks/plugin/tools -q
```

Provenance: ported from WecoAI's AIDE (the third layer of its
prompt-rules / hard-coded-guards / statistical-filtering defence), 2026-07-24.
The AIDE² "recursive self-improvement" claim itself is oversold — the paper
concedes no ignition — but these two mechanisms stood up.
