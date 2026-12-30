---
description: CCA lite, a single agent audit held to the CCA gate, whose findings only the tools may confirm
subagent: false
---

# CCA lite

You are running CCA lite: one agent, no subagents. Every step is recorded through the CCA gate
(`python -m cca_checks pipeline`), run at the LITE tier. LITE has no reviewer agents, so the gate
trusts tools only:

1. At `record L2.5` the gate runs again the check or repro test you name for every CONFIRMED, and
   refuses the record if the tool does not confirm it again. No tool dismisses a finding: one that
   no tool confirmed stays in the report as unverified. Your own reading never settles a finding.
2. Each fix must have a RED proof (`tautology verify`) and pass the fix audit (`fixaudit`).

**When a command prints `refused`, read its reason, fix what it names, and run it again. Never
work around the gate, never edit `.claude/audits/run-state.json`, and never commit or push.** If
you cannot satisfy a step, run `python -m cca_checks pipeline abort --reason "<why>"`, undo your
own edits to the project, and report why.

Arguments: `$ARGUMENTS`

Repository state when the command started:

!`git status --short`

!`git diff --stat HEAD`

## Step 0: tools and scope

Run `python -m cca_checks --help`. If it fails, stop: tell the user to run `pip install cca-audit`
in the Python that opencode's shell uses.

The arguments choose the scope: empty means the uncommitted changes (`git diff HEAD`) plus the
untracked files above; `files <path> ...` means those files whole; `commit <N>` means the last N
commits (`git diff HEAD~<N>`). `no-fix` anywhere means report only. If the scope is empty, say so
and stop. If it is over 400 changed lines or 8 files, stop and ask the user to narrow it with
`files`.

Start the run (add `--no-fix` for `no-fix`, and `--base HEAD~<N>` for `commit <N>`):

`python -m cca_checks pipeline start --tier LITE`

For Python paths, add `--pyright-file <path>` once per audited `.py` or `.pyi` file. Read the
`pyright_discovery` receipt before looking at the code. Include actionable, in-scope candidates in
L2 with tool origin `pyright-discovery`. Verify them through the same Step 2 claim checks as any
other candidate and report any unavailable coverage.

Note `run_id` from its JSON. Then read the prior bugs of these files, and keep what it prints in
mind while you look:

`python -m cca_checks bugs brief --root . --files <file> ... --out .claude/audits/runs/<run_id>/local-prior.json`

For each file run `python -m cca_checks capabilities --file <file>` and note its `claim_types`.

## Step 1: look (L1, L2)

Read the changed code one file at a time (`git diff HEAD -- <file>`, then the lines around it).
Look for, in this order: **bugs** (wrong results, unhandled errors, missing values, unclosed
resources, races); **security** (untrusted input reaching a shell, SQL, a path or eval; secrets
in code); **code defects** (a dead branch, a condition always true, a wrong variable). No style.
At most 10 findings, most severe first.

Write them as a JSON array to `.claude/audits/out/findings.json`, one object each:

`{"id": "L-1", "auditor": "cca-lite", "priority": "P1", "category": "undefined-name", "defect_class": "logic-error", "file": "src/a.py", "line": 12, "claim": "<the defect in one sentence>", "high_stakes": false}`

`priority`: P1 breaks behaviour or security, P2 breaks it for some inputs, P3 is minor.
`defect_class` is one of: secret-exposure, injection, access-control, fail-open, race,
identity-mismatch, data-integrity, numeric, logic-error, input-validation, error-handling,
resource-leak, performance, config-drift, packaging-deploy, test-weakness, doc-drift,
duplication, maintainability. Use a STANDARD or DEEP audit for identity-independent filesystem
namespace or root policy findings. Their `path-containment` proof needs independent architect
review. File requests governed by caller permissions are `access-control`. `record L2` refuses
`path-containment` here: never relabel or drop such a finding to pass. Run
`python -m cca_checks pipeline abort --reason "<its id and file:line>"`, report every finding you
have, say that this one needs `/audit-fix deep` with the same arguments (`/audit-fix hunt <path>`,
with `no-fix` if it was given, for code the diff does not touch), then stop.

Then record both layers (N is the number of findings):

`python -m cca_checks pipeline record L1 --detail "cca-lite" --output .claude/audits/out/findings.json`

`python -m cca_checks pipeline record L2 --unique <N> --output .claude/audits/out/findings.json`

## Step 2: settle (L2.5)

For a finding whose file lists a fitting claim type, run:

`python -m cca_checks check --claim-type <type> --finding-id <id> --file <file> --line <line> --symbol <name>`

For a Python finding with no claim type, write one small pytest file under
`.claude/audits/repro/` that fails only if the defect is real (it imports the project's module
and asserts the right behaviour), then run:

`python -m cca_checks repro --finding-id <id> --test .claude/audits/repro/<test file> --expect-error AssertionError`

Write `.claude/audits/out/L2.5.json`, one object per finding:

1. the tool printed CONFIRMED: that verdict, plus `"settled_by"` naming what ran:
   `{"claim_type": "<type>", "file": "<file>", "line": <line>, "symbol": "<name>"}` or
   `{"repro": "<test file>", "expect_error": "AssertionError"}`;
2. anything else, a tool's FALSE_POSITIVE included: a P1 gets `"UNCERTAIN"`, a P2 or P3 gets
   `"DEFERRED"`. If a tool ran, add `"tool_said"` with the `source` and `evidence` it printed,
   word for word. FALSE_POSITIVE means only that the tool found nothing of the kind it checks for,
   and the gate refuses it as a verdict here.

Example: `[{"id": "L-1", "verdict": "CONFIRMED", "settled_by": {"repro": ".claude/audits/repro/test_l1.py", "expect_error": "AssertionError"}}, {"id": "L-2", "verdict": "UNCERTAIN", "tool_said": {"source": "<source>", "evidence": "<evidence>"}}]`

Record it with the count of each verdict:

`python -m cca_checks pipeline record L2.5 --confirmed <n> --fp 0 --uncertain <n> --duplicate 0 --unverified <DEFERRED n> --output .claude/audits/out/L2.5.json`

With `no-fix`, go to Step 5.

## Step 3: plan (L3)

Write `.claude/audits/out/L3.json`: `{"to_fix": [<CONFIRMED P1 and P2 ids>], "deferred": [<CONFIRMED P3 ids>]}`, then:

`python -m cca_checks pipeline record L3 --to-fix <n> --deferred <n> --output .claude/audits/out/L3.json`

If `to_fix` is empty, go to Step 5.

## Step 4: fix (L4, L5, L5.4, L5.6)

Before the first edit, snapshot every project file a fix will change (never a test file):

`python -m cca_checks tautology snapshot <file> ...`

Then for each finding in `to_fix`, one at a time: put its failing test in the project's tests
(the repro test, moved, or a new one) and run it to see it fail; make the smallest change that
removes the cause; run it to see it pass. Write `.claude/audits/out/L4.json`:

`[{"fix_id": "FIX-1", "finding": "L-1", "files": ["src/a.py", "tests/test_a.py"], "sibling_patterns": [], "sibling_reason": "<why no other place has this defect>"}]`

`python -m cca_checks pipeline record L4 --fixes <n> --output .claude/audits/out/L4.json`

`record` refuses an L4 that leaves out a finding of `to_fix`. If you cannot fix or prove one, now or
at a later step, undo its edits, its test included, and declare it parked in place of its entry:

`{"fixes": [<the other entries>], "parked": [{"finding": "L-2", "reason": "<why it is not fixed>"}]}`

Then record L4 again and go on from there. The finding stays open, and the report says so.

Run the project's tests for the changed files, then
`python -m cca_checks pipeline record L5 --detail "<tests run>: green"`.

If the fix changes Python, add `--pyright-advisory` every time you record L5, including after
fixing a sibling site or rewriting a proof test. The L5 receipt compares the saved pre-fix tree
with the current tree. Read `pyright_advisory` and its receipt path from the latest L5 response,
and include its result and coverage in the final report.

Run `python -m cca_checks fixaudit check`. For each hit in its `sibling_hits`, either fix that site
too (add its file to the fix's `files` and record L4 and L5 again) or dispose of it in
`.claude/audits/out/L5.4-siblings.json`:
`{"run_id": "<run_id>", "hits": {"<hit_id>": {"disposition": "not_applicable", "reason": "<why>"}}, "skipped": {}}`.
A fix it flags under `mechanisms` needs `"failure_test": "<test node id>"` in L4; one flagged
`oversized` needs `"size_reason"`. Then `python -m cca_checks fixaudit record`.

Prove each fix's test was red before the fix:

`python -m cca_checks tautology verify --proof FIX-1=<test node id> --proof FIX-2=<test node id> --record`

When every finding was declared parked, run `python -m cca_checks tautology verify --no-proofs --record`.

A proof that is not RED means that test does not prove the fix: rewrite the test and repeat from
L4. Any edit after a record makes that record stale, and the gate will say so.

## Step 5: close and report

`python -m cca_checks pipeline close`. If it is refused, do what its reason names.

Then print one table, `| id | file:line | sev | verdict | settled by | action |`, where
`settled by` is the `source` of the tool that confirmed it, or `none`, and `action` is one of:
fixed (with the test), parked (CONFIRMED and declared parked in L4, with its reason:
`/audit-fix deferred` can take it), deferred (CONFIRMED and not fixed: a P3, or any finding of a
`no-fix` run), unverified (UNCERTAIN or DEFERRED, with its `tool_said` if it has one). Every
finding of L2 is in the table. End with this line, unchanged:

CCA lite: one agent, LITE gate, tool verdicts only, no independent review. Unverified findings
are leads, not results.
