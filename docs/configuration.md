# Configuration

For local bug and accepted-lesson context in CCA and standalone Codex auditors, see
[Local auditor memory](local-auditor-memory.md). This path works without a hosted serving upgrade.

## Claude Code Variant

Configuration is done by editing the agent files directly in `.claude/agents/` and `.claude/commands/`.

### Adding project context

Edit `audit-fix.md`, Step 1 prompt template:
```
Context: This is a [your project type]. Prioritize [your priorities].
```

### Disabling auditors

Comment out any agent launch in Step 1 of `audit-fix.md`.

### Changing priority criteria

Edit Step 2 in `audit-fix.md`:
```
P1 Critical: [your criteria]
P2 High: [your criteria]
P3 Nice-to-have: [your criteria]
```

### Tiers and domain dispatch

`/audit-fix` is tiered (FAST / STANDARD / DEEP), auto-selected in Step 0.6. To tune it:
- **Tier thresholds**: edit Step 0.6 (the FAST size/file limits), or force a tier per run with the
  `fast` / `deep` argument.
- **Which diffs trigger the conditional auditors**: Step 0.5 takes the five flags from
  `python -m cca_checks domains`, whose path lists and content patterns are in
  `cca_checks/domains.py`. A run may raise a flag the command left clear, naming the file and the
  reason in its report, and never clears one; to change the lists for every run, change that
  module.
- **Project invariants**: add your hard rules to the High-Stakes / Data-Integrity / Deployability
  auditor scopes (look for `CUSTOMIZE:`), and replace the `{PROJECT_CONTEXT}` placeholder in the
  Step 1 prompt template with your project's description.

`/audit-fix-v2` is a backward-compatible alias that just forces the DEEP tier.

## Deterministic layer

### Which languages are covered

Ask the installation, don't assume:

```
python -m cca_checks capabilities --file src/engine.rs
→ {"language": "rust",
   "claim_types": ["clock_leak", "error_swallow", "overflow", "panic_path", "taint", "unsafe_op"],
   "unavailable": {}}
```

`"language": null` means no backend covers that extension and every finding in the file rides LLM
adjudication. A claim type under `unavailable` is one whose tool is missing *here*: install it, or
expect those findings to escalate. Adding a language is documented in [extending.md](extending.md).

### Pyright advisory comparisons

For a Python DIFF audit, `pipeline start --pyright-file <path>` takes one repository-relative
argument per selected Python file. A spelling that differs in case or canonical Unicode
normalization selects the changed Git path when both spellings refer to the same file in the
checkout. The receipt uses Git's spelling and reports ambiguous matches as unavailable.
Discovery records `pyright-discovery.json` in the run directory before L1.
For a DIFF fix, add `--pyright-advisory` to `pipeline record L5` to compare the saved pre-fix tree
and the current fix tree. Each attempt writes a separate `pyright-l5-<id>.json` in the run directory.
The L5 entry stores its receipt path in `pyright_advisory.receipt`. Both comparisons are advisory.
The normal verification and test gates decide which findings can be fixed and which fixes can land.

The pilot analyzes changed `.py` and `.pyi` entry points with a CCA-owned standard profile and
the interpreter that launched CCA. It reads a bounded snapshot of Python source and stubs from
Git for import context, with the snapshot root and `src` on the search path. It covers up to 32
entry points and up to 3,000 Python blobs or 32 MiB of Python source per snapshot. Each analysis
uses the smaller of the configured timeout and 30 seconds. Project Pyright configuration, generated
artifacts outside the Git snapshots, and unchanged caller entry points are outside this profile.
An unresolved import, inline directive, partial response or missing tool is visible in the receipt.
If two Python paths resolve to the same snapshot file, the receipt reports the comparison as
unavailable before Pyright runs. On Windows, snapshot preflight refuses reserved file and directory
names before materializing Python source. [Windows naming rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)
On Windows, use a native Pyright launcher. CCA reports batch launchers as unavailable in
`capabilities` and advisory comparisons, and claim verification escalates.
The pilot matches pre-existing diagnostics by rule, message and source span on corresponding
unchanged lines in a Git diff that uses Python line endings, including shifts and Git-detected
renames. Source spans follow physical Python lines even when a string contains a Unicode
separator. Point checks and advisory anchors both exclude a diagnostic's terminal line when its
range ends at column zero on a later line. An identical diagnostic at a different site is reported
as new. A changed diagnostic message or span may need human review.

The receipt's `anchor` shows the first 200 characters of the source span. `anchor_sha256`
identifies the full span for matching, including any text after the preview.

### Installing the tools

| extra | pulls in | enables |
|---|---|---|
| `pip install "cca-audit[verify]"` | `hypothesis`, `pytest`, `pyright`, `mpmath`, `tree-sitter*` | the deterministic layer, except `taint` |
| `pipx install semgrep` | semgrep, isolated | `taint` claims (recommended) |
| `pip install "cca-audit[taint]"` | semgrep, in your environment | `taint` claims, accepting its pins |
| `pip install "cca-audit[numeric]"` | `hypothesis`, `pytest`, `mpmath` | `numeric` claims |
| `pip install "cca-audit[rust]"` | `tree-sitter`, `tree-sitter-rust` | Rust `clock_leak` + span resolution |
| `pip install "cca-audit[typescript]"` | `tree-sitter`, `tree-sitter-typescript` | TypeScript span resolution |
| `npm install -g typescript@6.0.3` | the pinned compiler (needs `node`) | TypeScript `definedness`, `type`, `nullability` |

**semgrep is not in `verify` on purpose.** `cca_checks` never imports it: it is resolved on PATH and
spawned, like `cargo`. But semgrep hard-pins `mcp==1.29.0`, `ruamel.yaml.clib` and `pywin32`, so
shipping it inside `verify` let an audit install rewrite packages unrelated to auditing. `pipx`
isolates it and still puts the binary on PATH, which is all `resolve_tool` needs. The `taint` extra
remains for anyone who wants it in-environment with those pins accepted knowingly.

The TypeScript compiler is installed globally with npm, not with pip. Any TypeScript of major 6
is trusted, and 6.0.3 is the version to install and the one CI pins; another major escalates.
`typescript` from the audited tree's `node_modules` is never run. Without `node` or the
global package, all three TypeScript claim types escalate. Without the `typescript` extra the
verdict can still confirm but never refute, since there is no span to scope a refutation to.

`pyright` stays in `verify`; it carries no such pins. The Rust toolchain is different again: `cargo`
and `clippy` belong to the target project and are not pip extras. Missing any of them escalates the
affected claim types; it never silently passes them.

### Environment knobs

| variable | default | what it bounds |
|---|---|---|
| `CCA_TIMEOUT_S` | 120 | each pyright / semgrep / pytest invocation, and each `cargo metadata` and git call that prepares a Rust check |
| `CCA_RUST_TIMEOUT_S` | 600 | each `cargo clippy` and `cargo test` invocation. Clippy always starts from a **cold** build of the crate and its dependencies, and a Rust `repro` does when git would see the crate's build directories or CCA cannot tell; that routinely exceeds the 120s above |
| `CCA_TS_TIMEOUT_S` | 600 | each TypeScript compiler run, which type checks the whole project and exceeds the 120s above on a large one |
| `CCA_MAX_EXAMPLES` | 200 | Hypothesis examples per property |
| `CCA_SUBSTRATE_TOL` | 1e-9 | relative divergence that confirms a numeric finding (bounded to [1e-15, 1.0]) |
| `CCA_SUBSTRATE_DPS` | 50 | decimal digits of the reference substrate |
| `CCA_CLOCK_STRONG_PARAMS` | `now,as_of,clock,…` | parameter names whose *dead* presence can confirm a clock leak, shared by the Python and Rust checkers |
| `CCA_CLOCK_WEAK_PARAMS` | `ts,timestamp,at,…` | names that only raise the question |
| `CCA_TARGET_PYTHON` | unset | the interpreter every checker that runs the project's tests (the Step 5.6 red proof, `repro`, `properties`) runs pytest with; unset, the project's venv at `.venv` or `venv`, else the interpreter running CCA. A property test also finds `cca_checks` there, appended after the project's own packages. A value naming no file stops the red proof before it reverts anything, and turns a repro or property claim UNCERTAIN |
| `CCA_REMOTE_SEMGREP` | unset | an ssh destination (alias or `user@host`) where semgrep runs when it cannot run locally; see [remote-semgrep.md](remote-semgrep.md). Read from the environment only, never from the audited repository |

A malformed value falls back to the default rather than crashing the checker (`CCA_TARGET_PYTHON` aside, since running the tests under another interpreter is the defect it exists to prevent): refusing to start
would take the whole deterministic layer down, and a layer that is down is indistinguishable from
one that found nothing.

The bug ledger and the hooks read three more:

| variable | default | what it sets |
|---|---|---|
| `CCA_BUGS_OWNERS` | the login `gh` is signed in as | the GitHub owners, comma separated, whose repositories may hold a run's pull request. The ledger searches only their repositories, and refuses a run whose repository belongs to anyone else |
| `CCA_DISTILL_MODEL` | the default in `cca_checks/bugs/distill.py` | the model `bugs distill --draft` asks for lesson proposals; its `--model` argument wins over it |
| `CCA_RUN_REGISTRY` | `~/.claude/cca/open-runs.json` | the file that lists the open runs, which is how the hooks find a run in a worktree below the session's directory. The hooks and `pipeline` must see the same value, or a run opened there is not guarded |

## Output Reports

### Output directory

Auditors return their findings as structured JSON, which the pipeline consumes as the **authoritative**
source. The Layer 1 auditors write no files: they run in parallel, and their replies are the whole
output. The agents of later layers may **optionally** write a human-readable trail to
`.claude/audits/` (the pipeline does not depend on these files). Files that may be created:

| File | Content |
|------|---------|
| `AUDIT_FPCHECK.md` | Findings-verification verdicts (Step 2.5) |
| `AUDIT_DIFFREVIEW.md` | Differential review of the fix diff (Step 5.5) |
| `FIXES.md` | Consolidated fix plan |
| `EXECUTION_LOG.md` | Run history |

On STANDARD and DEEP, `pipeline record L2.5` keeps the run's verdict rows as it accepted them in
`.claude/audits/runs/<run_id>/L2.5-ledger.json`. No command reads that file: it is there to put the
rows back when the ledger no longer agrees with them (Step 2.5b).

### The fix queue

An audit run that queued findings leaves `.claude/audits/runs/<run_id>/queue.json` when it closes. It
holds each finding's status (`pending`, `fixing`, `committed`, `pr_open`, `waiting`, `parked`,
`blocked`, `skipped` or `dropped`), its branch, commit and pull request, what it waits for, and where
the fixes land. Only the package writes it: read it with `python -m cca_checks pipeline queue`, and
change it with that command's `hold`, `skip`, `pause`, `resume` and `stop`. `hold` sets aside a fix
whose push or pull request was refused: it becomes `waiting` for nothing, the next finding is taken,
and `/audit-fix continue` offers it again.

Where a fix lands is decided once, when the first one starts, or for a deferred run when that run
starts. `origin`'s default branch is fetched first:

| What was audited | Where each fix goes |
|---|---|
| code already on the default branch | a branch `cca/<run_id>/<finding id>`, or the next free name, such as `cca/<run_id>/<finding id>-2`, when a branch of an earlier try is there; it starts from the default branch as it is when that fix starts (the exceptions are below), and gets a pull request of its own |
| a branch's own changes | one commit per bug on that branch, in its pull request |
| uncommitted changes | nowhere until they are committed: you are asked once |

The default branch is fetched before each fix with a branch of its own starts, so the fix holds every
fix merged into that branch before it, and none whose pull request is still open. Each time, `origin` is
asked which branch is its default one, and this clone's `origin/HEAD` is set to the one it names once
the clone has that branch. When `origin` cannot be fetched, or does not answer within 60 seconds,
`pipeline start` prints a note and uses the last known state. For a queue that publishes, `pipeline
queue check` fetches it too. When that fetch fails, it does the same, and any answer it then gives says
so in its `note` as well. After a failed fetch, a clone whose `origin/HEAD` is missing or unusable takes
the `origin/master` it holds, or else its `origin/main`, for the default branch, even where `origin` uses
another one.

A queue that publishes is refused in two cases, because its push could carry commits that `origin` never
had. Both are checked when a fix with a branch of its own starts, and again before `pipeline queue
check` prints a push, so they also hold for a fix that an older version committed:

- `origin`'s default branch is not known after the fetch. That is so when `origin` names no default
  branch, as an empty one does, unless the branch that this clone's `origin/HEAD` names could be
  fetched from it; when it names one that could not be fetched and that this clone does not have; and
  when `origin` could not be fetched and this clone has no `origin/HEAD`, `origin/master` or
  `origin/main`. The start that decides the landing is refused for this too, also when the fixes are
  commits on the audited branch. The refusal names the commands that tell the clone; an empty `origin`
  needs its default branch pushed first.
- The default branch lacks the commit the fix starts from, and what was checked out when the landing was
  decided was a detached HEAD or the branch that is the default one now. A branch that was the default
  one only then is not covered.

A refusal for a rewrite is described below. Otherwise, when the default branch is not known, do what the
refusal says; when that branch lacks the commit, bring the commit to `origin`'s default branch as it is,
not squashed or rebased. In both cases you can publish nothing instead: start with `--no-pr`, or run
`/audit-fix continue no-pr` when a fix is committed already. You can also end the queue with `pipeline
queue stop`.

For a queue that publishes, `pipeline queue check` also refuses fixes that are commits on the audited
branch when that branch is `origin`'s default branch, because the push would put them there without a
pull request. Publish nothing, or push the branch under another name, which carries every commit on it
that `origin` lacks, and open the pull request yourself; the refusal names the commands, unless it is
for a rewrite (below).

When the fixes were given branches of their own at an earlier start, and the default branch does not
hold the audited commit, git's log of that branch in this clone decides:

- The log shows that the branch once held the commit, as after a rewrite of its history: the start is
  refused, and the queue file stays as it was. In a shallow clone, run `git fetch --unshallow` and
  start again. When the clone is not shallow, or the start is refused again, end the queue and audit
  the code again.
- The log does not show that: the fix starts from the queue's `base`, the commit that was checked out
  when the landing was decided, and a note says that its branch also carries the commits the default
  branch lacks. A queue that publishes is refused instead when what was checked out as the landing was
  decided was a detached HEAD or the branch that is the default one now.

For a queue that publishes, `pipeline queue check` also refuses a fix when, by that log, the default
branch once held the commit the fix started from and no longer does. For fixes that are commits on the
audited branch, it checks this only when that branch is the default one.

The start that decides the landing is refused as rewritten when, by that log, `origin`'s default
branch held the commit checked out now at some time since the audit started (for an audit closed by
0.22.1 or older, since it closed) and no longer does. A loss before that does not count. The start of
a deferred run does not check this.

Git's log of a branch can be switched off, and git drops old entries. A rewrite it does not show goes
unnoticed: fixes that were given branches of their own at an earlier start are handled as when the log
does not show that the default branch once held the audited commit (above), and a new landing is decided
on the default branch as it is.

The P3 commit of a deferred run starts from the commit that was checked out when that run started,
because that is the code the run judged.

A queue that publishes nothing follows the same rules. The default branch is the one of `origin` when the clone knows
it, so a fix merged only into a local branch is not in it until the fix reaches `origin`'s default
branch. Otherwise it is the local `main`, or `master` when there is no `main`, and a fix is in it as soon
as it is merged there. In a clone without a default branch, each fix starts from the commit that was
checked out when the first one started, the `base` of the queue.

Pushing needs an `origin` on GitHub, `gh` signed in, and write permission on the repository. With any
of them missing, or with the `no-pr` argument, every fix stays a local commit and the report says so.
`/audit-fix continue no-pr` does the same for a queue that was publishing, from then on.

The start that decides where the fixes land is refused, also with `no-pr`, when the branch checked out
has a name that a shell would read as more than a name (it holds `$`, `;`, a quote or the like), because
the commands that switch to that branch and push it name it. When `origin`'s default branch has such a
name and is not the branch checked out, that start is not refused for it; `pipeline queue check` is, but
only where it would print the command that opens a pull request, which names the default branch.

### Fix audit files (L5.4)

The fix audit layer writes these files, and its tool reads them back, so unlike the trail above
they are part of the run. Paths are relative to `.claude/audits/`.

| File | Written by | Content |
|------|------------|---------|
| `runs/<run_id>/fixaudit.json` | `fixaudit check` | The deterministic report at one tree: fix hunks, sibling hits (hop 1), the hop 2 sites found only from a sibling fix, the sites every check of the run listed, mechanism flags, sizes, the auditors to dispatch, and the hunks changed since the last pass |
| `runs/<run_id>/fixaudit-pass-<k>.json` | `fixaudit record` | Each auditor pass's verdict file as kept; the next pass's delta and its `RESOLVED` rows are measured from it |
| `runs/<run_id>/fixaudit-journal.jsonl` | `fixaudit journal` | Append-only, one row per repair cycle; the 3-cycle cap is counted from it |
| `runs/<run_id>/fixaudit-backlog.json` | `fixaudit record` | The run's backlog: every OUT_OF_SCOPE row of its kept passes (FA id, pass, fix, finding, priority, file, line, claim), the findings outside the lines the run changed, then every hop 2 sibling site (S id, fix, finding, file, line, hop, pattern, reason), found only from a sibling fix; kept out of the fix loop and the deferred pool, and listed in the final report |
| `runs/<run_id>/fixaudit-appended.json` | `fixaudit record` | The pass numbers whose verdicts already reached the side ledger, so a retry appends none twice |
| `runs/<run_id>/L5.4-siblings.json` | `fixaudit record` | The run's copy of the sibling dispositions it recorded with |
| `.fixaudit_snapshot/pass-<k>/` | `tautology snapshot --snapdir` | The files pass `k`'s repairs edit, as that pass audited them: the baseline of each fix audit finding's red proof (`--proof FA-<k>-<n>=<node>@<snapdir>`) |
| `.fixaudit_snapshot/siblings/` (then `siblings-2`, ...) | `tautology snapshot --snapdir` | The sibling files a fix edits after the Step 4 snapshot, taken before their first edit: the baseline of a sibling's red proof (`--proof <FINDING>=<node>@<snapdir>`) |
| `out/L5.4.json` | the auditor pass | The verified verdict file of the current pass (STANDARD and DEEP) |
| `out/L5.4-siblings.json` | the agent | The open run's `run_id`; under `hits`, one disposition per sibling hit (`not_applicable` with a reason); under `skipped`, a reason per skipped non-test file |
| `FIXAUDIT_LEDGER.jsonl` | `fixaudit record` | Append-only, one row per fix audit verdict across runs; kept apart from the disposition ledger |

The prefix tree and every audited tree are also pinned as git refs, `refs/cca/<run_id>/prefix`
and `refs/cca/<run_id>/pass-<k>`, so `git gc` cannot prune them while the run is open. `pipeline
close` and `pipeline abort` delete them.

## Recovering anchors from older runs

Older ledger rows may have no finding anchors. Recover them from local archived runs and
git objects with a dry run first:

```bash
python -m cca_checks.bugs.recover_anchors --repo /path/to/clone --json
```

Repeat `--repo` for each repository. The default archive is `recorded/` under the bug ledger
directory; repeat `--archive /path/to/archive-parent` to inspect other captured runs. A row
must match the archive's repository and run, and its finding file must appear in both L2
and its own L4 fix. Symbol locations come from the archived input tree, with their hashes
taken from the landed fix. The captured repair must match that landed symbol or file.
Missing input trees can supply file context, but never a guessed symbol. Unsupported rows
remain unanchored and appear in `unresolved` with a reason.

After reviewing the plan, rerun with `--write` to append provenance-bearing annotations to
`anchors.jsonl`, then run `python -m cca_checks bugs rerender --all` to update generated memos.
Neither command rewrites the bug ledger. Record, prior-brief and bug-row readers share these rules:
authored anchors take precedence, and an annotation must match the row's repository, fix
commit, run and recorded files. Repeating recovery skips rows already carrying effective
anchors. No network request, dependency installation or audited repository command is needed.

### Older findings without run IDs

Some historical rows were parsed from fix commit messages and have no run ID. Inspect a
separate Git evidence plan with:

```bash
python -m cca_checks.bugs.recover_git_anchors --repo /path/to/clone
```

Repeat `--repo` for each local clone. Recovery requires the exact finding ID and summary in
that commit's own parsed bullet. A source filename must be unambiguous within the row's files
and actually changed by the fix. Alternatively, an explicitly quoted Python definition or
function call must identify one changed definition. Duplicate definition families are refused.
Trailing test and fixture references cannot supply a production location.

These annotations provide file context only. Their hashes come from regular UTF-8 blobs at
the recorded fix commit, never the working tree. Version 2 provenance binds the original null
or non-null run ID, finding, ordinal and summary to the commit message hash and explicit
references. Definition-based references also retain the parent and both definition hashes.
The historical evidence tier is preserved; this does not establish a verified false positive.

Add `--single-file` to also anchor a fix that changed exactly one production file. Such a row
gets a file-level anchor with no symbol and the provenance method `git-single-production-file`.
Test, documentation and configuration paths do not count as production: `tests/`, `test/`,
`fixtures/`, `docs/` and `.github/` count only as the first path component (a nested
`src/pkg/fixtures/<name>.py` is a production file), while `test_*`, `*_test.*` and `CHANGELOG*` names
and the extensions `.md .txt .json .jsonl .yaml .yml .toml .cfg .ini .lock` count at any depth.
Findings with the prefixes `ENV`, `DEP`, `DEPLOY` and `DOC` are refused, as are fixes with more than
one parent, more than one production file, or a production file the row does not list. The
provenance records the exclusion list version (currently 1). The flag applies only to rows the
bullet rules refuse; a row they anchor keeps that anchor. The dry run's JSON carries
`write_allowed` and, when it is false, `write_refusal`. `--write` is refused unless the
installed brief ranking reader understands this method; a refused `--write` writes nothing and
exits 1. The plan was sized on 213 rows on
2026-10-28, which fell to about 92 the same evening after other recoveries; the real count is
unmeasured until the dry run.

Add `--leading-stem` to also anchor a fix that changed two or more production files when the
row's summary opens with the name stem of exactly one changed source file: "ledger_writer
TOCTOU race" anchors `<package>/ledger_writer.py`. An id prefix such as `F-07:`
or `BUG-001:` and an opening backtick are skipped. The word must have four or more characters
and not be a generic stem (`main`, `utils`, `config`, `core`, `store`, `cli`, `api` and the like),
the file must have a source extension (`.py .js .ts .tsx .jsx .rs .go .sh .ps1 .sql`) and be in the
row's files, and the summary must name no other changed file. The same exclusions, prefix
refusals, single parent and blob checks as `--single-file` apply. The anchor is file level with
no symbol, under the provenance method `git-leading-stem-file`, which records the word that named
the file. The rule runs only on rows the bullet and single-file rules refuse, and `--write` is
gated on the same reader as `--single-file`. Measured 2026-10-29 on 128 already-anchored
multi-file rows, it picked the anchored file 121 times (0.945); that set is not the population
the rule targets, so read a sample of the dry run before writing.

After reviewing the JSON plan, add `--write` to append supported annotations, then run
`python -m cca_checks bugs rerender --all`. Existing annotations and authored anchors retain
precedence. No ledger row, missing run ID, severity or proof flag is rewritten.
