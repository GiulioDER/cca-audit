# Changelog

> This is a record. Each entry is a record of its release; add new entries under Unreleased and leave released ones as they stand. What is current is in the live documents named in [AGENTS.md](AGENTS.md).

All notable changes to `cca_checks` — the deterministic verification layer behind CCA-Audit's
`fp-check` gate — are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions are the `cca_checks` package
version from `pyproject.toml`, not the surrounding agent-prompt tooling (which is unversioned).
Dates and content are sourced from `git log` and `docs/v3-design.md` §7 — nothing here is invented.

## [Unreleased]

**A wrong row of the disposition ledger can be corrected.** The ledger is append-only, and a row
with a wrong verdict, a repeated row, or a row for an unknown finding or for none was refused with
advice to append another row, which made it worse, or to end the run, which on a DEEP hunt throws
the whole audit away. A row with `"corrects": "<why>"` now replaces every earlier verdict row its
run has for that finding, and one without a verdict withdraws them. The wrong row stays in the file.
The corrected row is held to every rule of an ordinary one, and the gates, the false positive
records, the backfill and the scorecard count only the rows left in force. The refusals say how to
correct a row and tell too few rows from too many. A verdict row changed after L2.5 is recorded
makes `pipeline close` refuse until it is put back or L2.5 is recorded again. A byte of the ledger
that is not valid UTF-8 is read as a replacement character, and no longer stops the run. Run
`cca-audit install` again, `cca-audit install-codex` for Codex and `cca-audit install-opencode` for
opencode: instructions installed earlier say to end the run over a wrong row, and an older copy of
the scorecard counts a corrected row twice.

**Hosted CCA briefs lead with applicable accepted lessons.** The dispatch summary lists record
IDs in the order they appear in the brief, with lessons before prior bugs. Local briefs follow
the installed RE-call reader's order.

**A fix made before its plan is recorded is refused, in fix runs and deferred runs.** Every fix is
measured from a tree CCA keeps when L3 is recorded, and that tree was compared with nothing. When the
file a finding cites had changed since the audit, its fix run opens with the verdict owed: a fixer that
had already edited put the fix into that tree, the fix audit saw an empty diff, and a P2 owed no red
proof. A deferred run had the same gap between its start and L3. Both start from committed work, so
`record L2.5` of a fix run, and `record L2.5` and `record L3` of a deferred run until its plan is
recorded, now refuse while the tree is not the one the run started from. The refusal names the files,
up to 20, and says what to undo and how to go on. A `/cca-lite` run may still start over
uncommitted work and is not held to this. `fp-check` now writes the property file of a numeric finding
under `.claude/audits/out/`, where it does not read as such an edit. The `repro` and `numeric` checks of
Python code, and the tests `pipeline queue check` runs, now run with `PYTHONDONTWRITEBYTECODE=1`,
because a `__pycache__` left by them read as an uncommitted change in a repository that does not
ignore it.

**A Rust check keeps cargo's own files out of git's sight.** The Rust `repro` left `target/` in a
project that does not ignore it, and both it and clippy created or rewrote a missing or outdated
`Cargo.lock`. A fix run could then be refused for files nobody edited. The `repro` now builds in a
temporary directory when git would see the crate's own or CCA cannot tell, and both checks pass
`--locked`. A crate whose lock file is missing or out of date is therefore `UNCERTAIN`: update and
commit the file, then start the run. A missing lock file is created only where git ignores it or
there is no repository. Files written by the project's own tests and build scripts are not held back.

**A Rust `repro` confirms only when its output shows that the test harness started.** When cargo could not
launch the built test, its own error could contain the words a finding predicted, such as
`Permission denied`, and the finding was `CONFIRMED` though no test had run. Standard output must now hold the
standard harness's line `running N tests`. A test that fails without printing it, as one with
`harness = false` can, is therefore `UNCERTAIN`.

**The refusal of a `path-containment` finding on FAST and LITE says how to go on.** `record L2` said
only that the class requires STANDARD or DEEP, and an open run cannot change tier, so the easy way
past it was to relabel the finding or drop it. The refusal now names the run's tier, the command that
ends the run and the tiers that accept the finding. `audit-fix.md` and the LITE command say how to go
on. Run `cca-audit install-opencode` again to get the new LITE command.

**The refusal of a deferral at L2.5 states the rule of the run's own tier.** It said that only FAST
may pass any P2 or P3 on unverified. LITE may too, so an agent on LITE could give up a deferral it
was allowed. The refusal now names the tier and what L2.5 may pass on unverified there, and says how
to give each finding it names a verdict.

**`record L4` accepts an entry that names its finding `finding_id`.** That spelling was allowed, but
the command ended in a traceback. A file that an older version stored with it, for a fix that was
parked, could also break `pipeline deferred`, the start of a deferred or fix run, and the close of a
run that queues fixes, even when they were about another run.

**An L4 entry that names its findings in two ways answers all of them.** With both `finding` and
`findings`, only the first was read. A fix run accepted a file that also claimed another finding, and
a deferred run could hide a fix of a finding nobody confirmed. The fix audit now counts a fix
once, however many findings it names, both when it checks the fix's size and when it chooses the
auditors.

**`record L2` refuses a finding that names no place.** A finding without a `file` or a `line` was
accepted, and a later step could end in a traceback: L2.5 on LITE, or every start of its fix run. The
refusal says what the two fields hold. `line` 0 means the whole file.

**A finding checkpoint can be saved again after L2.5 is recorded.** Recording L2 again makes every
checkpoint stale and L2.5 owed, but `pipeline checkpoint` refused to renew them, so the run could
only be aborted. A checkpoint's evidence can now also be corrected after L2.5. The refusal of
`record L2.5` says how to renew a stale checkpoint.

**`record L3` is refused in a `no-fix` run.** Such a run closes after L2.5 (L2.6 on STANDARD and
DEEP) and leaves its CONFIRMED and DEFERRED findings to a later deferred pass, but it accepted a fix
plan. When the plan had a queue, `pipeline close` opened a fix queue for a run that was told not to
fix. The same finding was also in the pool of the deferred pass, so it could be fixed a second time
while the first fix waited to be merged. The refusal names `pipeline close` as the next step.

**`record L4` refuses to leave out a finding the plan holds.** A deferred run that planned three
fixes could record one and close: the other two confirmed findings were then in no pool, no queue
and no report. The same held for a `/cca-lite` run until its proofs, and for `L4 --fixes 0`. Now
every finding of L3's `to_fix` has a fix in the L4 file or is declared parked there with a reason:
`{"fixes": [...], "parked": [{"finding": "<id>", "reason": "<why it is not fixed>"}]}`. A declared
finding is never counted as fixed. The run's summary lists it under `declared_parked`; from a LITE
run it joins the pool `/audit-fix deferred` takes, with its reason and a full repair budget, and from
a deferred run it waits for a person. So a LITE run that cannot fix a confirmed finding, a P1
included, can now close and say so, where it could only be aborted. Outside LITE a fix that an
earlier L4 of the run listed keeps its entry when it is reverted, as before, and a fix run still ends
with `pipeline end-fix`. `pipeline close` refuses when the stored plan or L4 file is lost, and a run
whose L4 an older version recorded reports what that file left out. `record L2.5` refuses to dismiss
a declared finding as out of scope, because the first run confirmed it. Recording L3 again over fixes
that are already made is refused as before, but no longer leaves the checkout on a new branch without
them. Run `cca-audit install-opencode` again to get the new command.

**Where the fixes of a queue land is decided after `origin` is fetched.** The first fix of a queue
decided it before the fetch, and a deferred run without one. A clone that did not know its default
branch, or fetched only another one, could give each fix of a feature branch a branch and a pull
request of its own, which carried the feature's commits too. Both now ask `origin` first which branch is
its default, and set the clone's `origin/HEAD` to the one it names once the clone has that branch, also
when it named another before or was set by hand. When the clone still does not know after that, and the
fixes would be published, the start is refused and names the commands to run.

**A queue is told that history was rewritten only when git's log shows it.** A default branch without
the audited commit used to be reported as rewritten, also when it had never held that commit. The first
fix of an audit, whose start decides where the fixes land, is refused as rewritten when this clone's
log of `origin`'s default branch shows that it held the checked out commit at some time since the audit
started and no longer does (for an audit closed by 0.22.1 or older, since it closed). A fix whose
branch of its own was decided on at an earlier start is refused when the log shows that the default
branch once held the audited commit and no longer does. When the log does not show that, a queue whose
landing was decided earlier, 0.22.0 and 0.22.1 included, goes on from the commit its fixes were to
start from, with a note; it is refused, with the reason, when it publishes and what was checked out
as the landing was decided was a detached HEAD or the branch that is the default one now.

**A fix queue no longer publishes commits that `origin` never had, in two cases it missed.** An
`origin` that was just created and is still empty has no default branch. The local `main` was taken for
it, and the printed push would have published the whole history. And a fix that an older version had
committed on top of unpushed commits of the default branch, or of a detached HEAD, still got its push
and its `gh pr create`, although the next fix of that queue was refused. What may be published is now
checked when a fix starts and again before `pipeline queue check` prints the commands. A queue that
publishes is refused while the clone does not know `origin`'s default branch after the fetch, also when
the fixes are commits on a feature branch. An `origin` that names no default branch, such as a
repository deleted and created again, is refused too, whatever else this clone still holds from
earlier, unless the branch that its `origin/HEAD` names could be fetched from it. `pipeline queue
check` also refuses fixes that are commits on the default branch itself, because the push would put
them there without a pull request. It refuses a fix as well when git's log shows that the default
branch once held the commit the fix started from and no longer does, because the push could bring back
what was removed; fixes that are commits on a feature branch are not checked for that. The refusal
says how to go on. A queue that publishes nothing, and one without a GitHub `origin`, work as before.
For a queue that publishes, `pipeline queue check` says when `origin` could not be fetched: before it
refuses, and in the `note` of any answer it gives, also when the fixes are commits on the audited
branch.

**`pipeline queue update` merges the branch the pull request targets.** It merged the default branch,
which may be another one once the default has changed on GitHub. In a clone that did not know
`origin`'s default branch, that could be the local `main` or `master`, with commits that were never
pushed. The target is now fetched from `origin`. When that fails, the last state this clone has of it
is used, with a note; when it has none, the update is refused.

**`pipeline queue check` gives advice that works when a shell cannot use the default branch's name.**
It said to rename the branch, or to work on another one, and start again, which does not help a fix
that is committed already. The refusal now says to rename the default branch on `origin` and run the
refused command again, or to publish nothing.

**The fetch before a fix ends after 60 seconds.** A server that did not answer kept `pipeline start`
waiting without a limit. It now ends as any failed fetch does: a note, and the last known state. During
that fetch git does not ask for a username or password on the terminal, and Git Credential Manager is
told not to ask either. Another credential helper, an askpass program or `ssh` may still ask; the
fetch is ended at the limit all the same. When that fetch has failed, `gh` gets 30 seconds instead
of 60 to say whether you may push, because the clients cut a command off after two minutes.

**The `queue stop` and `queue resume` commands that `pipeline start` prints name their queue** with
`--run`, so they act on the queue the message is about.

**On LITE no tool dismisses a finding any more.** A `/cca-lite` run dropped a finding as a false
positive when the check the agent named found nothing at its line. A check finds only problems of its
own kind, so one that had nothing to do with the finding could drop a real P1, and no later step of a
LITE run looked at it again. `pipeline record L2.5` now refuses a FALSE_POSITIVE on LITE, whatever
tool it names, and says what to write: UNCERTAIN for a P1, DEFERRED for a P2 or P3, with what the tool
said kept beside it. The report shows such a finding as unverified instead of dropped, so expect more
leads to read; `/audit-fix deferred` can take the P2 and P3 ones, and judges those in changed code.
FAST, STANDARD, DEEP and the checks are unchanged. Run `cca-audit install-opencode` again to get the
new command: the gate refuses the false positives the old one records.

**`record L4` refuses a fix for a finding L2.5 did not confirm.** Outside a fix run the ids in the L4
file were compared with nothing, so a fix could answer a finding that was UNCERTAIN, a false positive
or passed on unverified, or one that does not exist. A LITE run has no architect to notice, so it
could close with that fix in it. The ids are now compared with the verdicts L2.5 stored, and the refusal
names each wrong one and its verdict. When those verdicts are lost, `record L4` refuses as well, and
says to undo the run's edits, abort the run and start again.

**`record L6` and `pipeline close` refuse when the verdicts of L2.5 they need are lost.** When the
stored `runs/<run_id>/L2.5.json` was missing or unreadable, or had lost a verdict, after L2.5 was
recorded, both read it as a run without that verdict. `pipeline record L6 --detail APPROVED` accepted
an approval without the architect's ACCEPT or REJECT of a false positive, and `pipeline close` left the
findings L2.5 had passed on, and the confirmed ones of a `no-fix` run, out of the pool a later
deferred run takes. Both now read the stored L2 and L2.5 as L3 does, held to their shape and to the
counts L2.5 was recorded with, and refuse when they do not agree; `close` refuses before it writes
the fix queue or the run summary. The refusal names the file and a way out. Before L4 that is to record
the named layer again, then each later layer the run owes, and, if one of those records is refused, to
end the run with `pipeline abort` and start again. Once L4 is recorded the refusal names `pipeline
abort` instead. After a refused `record L6` the edits are then reverted and the run started again, for
a fix run with `/audit-fix continue`. After a refused `close` the fixes are kept and committed, and the
same code is audited afresh, because an aborted run leaves no pool. A REVISE or BLOCKED without
`--output` decides no false positive and is recorded as before, and a run whose L2.5 left no finding
to a later pass, such as a fix run or a deferred run, closes as before.

## [0.22.1] - 2026-12-30

**Upgrade note: reinstall every client.** After `pip install -U cca-audit`, run `cca-audit install`,
`cca-audit install-codex` and, for opencode, `cca-audit install-opencode`: the pipeline instructions
and the `fp-check` prompt changed with the package. A fix queue that 0.22.0 left unfinished can be
resumed with this version.

**Each queued fix starts from the default branch as it is when that fix starts.** Every fix of a
queue used to start from the commit that was checked out when the first one started, so a fix to a
file that a merged fix had already changed was written on old code, conflicted at `pipeline queue
check`, and was built and audited twice. `pipeline start --mode FIX` now fetches `origin` first and
branches from the default branch. When the fetch fails it says so and uses the last known state; when
the default branch no longer holds the audited commit it refuses. A finding whose file changed since
the audit is judged again, as before. Fixes that are commits on the audited branch are unchanged, and
a queue that 0.22.0 started carries on under the new rule without an edit. Any existing branch of
an earlier try is now left as it is, and the next try gets the next free name, such as
`cca/<run_id>/<finding id>-2`; 0.22.0 used a branch again when it was still at the base.

**`record L2.5` compares the disposition ledger with the L2.5 file finding by finding.** On STANDARD
and DEEP it compared only the totals per verdict, so a finding could be dropped as a false positive
while its ledger row said CONFIRMED, or while it had no row at all, when another finding made up the
count. Each finding the file gives a verdict must now have exactly one row in
`AUDITOR_SCORECARD.jsonl` for the run, with its `finding_id` and the same verdict. The refusal names
each finding that has no row, more than one, a row the file does not account for, or another verdict
there. The rows Step 2.5b describes already carry both fields, so their format is unchanged.

**A finding of a hunt can no longer be dropped as out of scope, however many runs follow the hunt.**
A hunt audits whole files, so it has no diff a finding could be outside of. `pipeline record L2.5`
refused an `out_of_scope` false positive only when the run directly before it was the hunt. In a fix
run after a deferred run after a hunt, a confirmed finding judged again could be dropped that way, and
the hunt itself could refute its own findings with it. The check now follows the chain of runs back
to the one that began it, and refuses the reason when that is a hunt, naming its run id. When a run's
summary in the chain is missing or unreadable, `out_of_scope` is refused too: restore the summary, or
give the finding UNCERTAIN. Every other verdict and reason is recorded as before, and so is
`out_of_scope` after a DIFF audit or a `commit:<sha>` parent. The fix queue now has `fp-check` told
the mode of the run the chain began with.

## [0.22.0] - 2026-12-29

**Upgrade note: reinstall every client.** After `pip install -U cca-audit`, run `cca-audit install`,
`cca-audit install-codex` and, for opencode, `cca-audit install-opencode`. The commit guard now needs
the seven files installed beside it, and an older copy of the scorecard or the tautology check under
`.claude/tools/` cannot record its layer with this version. Python code that imports the run steps
from `cca_checks.pipeline_state` must import them from their new modules, listed below.

**The tautology check refuses to run with an older package.** The part that says which proofs a run
owes, and the part that reads a proof's evidence, are now the modules `cca_checks.owed_proofs` and
`cca_checks.proof_evidence`. When a copy of `cca_tautology_check.py` from this version needs one of
them and cannot load it, it stops with exit code 1, names the import that failed and asks for the
matching version, and L5.6 is not recorded. Its commands, its other messages and the files it writes
are the same.

**The run state is now ten modules.** Starting, recording, pausing and closing a run moved out
of `cca_checks.pipeline_state` into modules of their own, which `docs/architecture.md` lists. The
`pipeline` commands, their messages and the files they write are the same, so a run opened by an
older version can be finished by this one, and the reverse. Python code that imported `start`,
`record`, `close`, `abort`, `pause`, `resume`, `checkpoint_finding`, `deferred_report` or
`write_deferred` from `pipeline_state` imports them from `run_start`, `run_record`, `run_close`,
`run_pause`, `checkpoint_gate` and `deferred_offer`. Install again with `cca-audit install` if
your project runs its own copies under `.claude/tools/`: an older copy of the scorecard or the
tautology check cannot record its layer with this version.

**The commit guard is now eight files.** `cca-audit install` and `install-opencode` copy seven
`cca_guard_*.py` files beside `cca_pipeline_guard.py`, so that each can be read, tested and audited
on its own. What the guard allows and refuses is the same, and `settings.json` needs no change:
it still names `cca_pipeline_guard.py` alone. Install rather than copying that one file. Without
one of its parts the guard cannot read a command, and while a run is open it refuses every command
it cannot show to be harmless. A reinstall and `pipeline abort` still run, unless a path or a reason
in them spells `git` or `commit`: run those from a terminal of your own.

**Python DIFF audits can preview new Pyright diagnostics before Layer 1.** L5 can record an
advisory comparison with the saved pre-fix tree. Both comparisons preserve the existing finding
and fix gates. Pyright claim settlement now requires a valid process result and diagnostic envelope
before analyzer silence can support refutation.

**Pyright checks refuse Windows batch launchers.** Capabilities and advisory comparisons report
the launcher as unavailable. Claim verification escalates to keep audited paths out of shell
argument parsing.

**Pyright receipts report identical new errors at different source sites.** Fixing an error in one
function can no longer hide the same error introduced in another. An unchanged diagnostic still
matches when its lines shift or Git detects that its file was renamed, including in files that use
standalone carriage returns as line endings.

**Pyright diagnostic anchors preserve Unicode separators in strings.** An unchanged diagnostic
keeps its source match when an earlier string gains a Unicode line separator.

**Pyright discovery recognizes case and Unicode spelling variants.** A selection that differs in
case or canonical Unicode normalization is scanned once under its Git spelling when both paths
refer to the same changed file in the checkout.

**L5 keeps each Pyright advisory receipt separately.** If a repeat L5 attempt is interrupted,
its predecessor still points to the receipt for its own comparison.

**Pyright advisory comparisons refuse snapshot file collisions.** If the filesystem maps two
Python paths to the same file, discovery and L5 report the comparison as unavailable.

**Pyright point checks respect multiline diagnostic endpoints.** A diagnostic that ends at column
zero on a later line covers only the preceding lines, consistent with advisory receipts.

**Pyright receipts limit diagnostic source previews.** Each anchor shows up to 200 characters,
and matching still accounts for the complete source span.

**Pyright advisory snapshots reject reserved Windows path components.** The comparison reports
unavailable when a Python source path contains a reserved file or directory name.

**Filesystem containment fixes have their own proof in STANDARD and DEEP.** The checker requires
an excluded request and a separate allowed control through the real entry point under two OS user
identities. The architect verifies the test evidence. Caller-dependent permissions keep the
existing `access-control` proof with its routed request and owner control.

## [0.21.0] - 2026-12-25

**Upgrade note: reinstall every client, and expect `/audit-fix` to push.** After `pip install -U
cca-audit`, run `cca-audit install`, `cca-audit install-codex` and, for opencode, `cca-audit
install-opencode`: the `/audit-fix` command, the agents, the guards and the Codex skill changed in this
release. The guards of an older install expect a layer that a fix run no longer records, so they would
hold every fix's commit. Where `gh` reports write permission, fixes are now pushed and their pull
requests opened; `/audit-fix no-pr` keeps them local.

**`/audit-fix` fixes each P1 and P2 in its own run, commit and pull request.** Until now one run
planned every confirmed bug into one batch, judged the combined diff and made one commit, and larger
batches had more bugs found in their own fixes: over 103 stored runs, 0.18 confirmed per fix in the
runs that fixed one bug and 0.80 in those that fixed four or more (a correlation, 11 single-fix runs;
the prediction to test, and the correction of its baseline, are in
`docs/preregistrations/2026-12-25-per-bug-fix-runs.md`). Now the
audit run queues its confirmed P1 and P2 findings and closes. Each one then gets a fix run that owes
every gate from L4 to the architect's approval, for that finding alone, and must end in exactly one
commit, before the next bug starts. A bug that is parked or blocked no longer holds back the others.

- **Pushing is new.** Before a fix's pull request opens, the fix is merged with the default branch and
  with the other open fixes, and their tests run on the result. A clean fix is pushed on a branch of its
  own; one that conflicts waits. In an audit of a branch's own changes, each fix is a commit on that branch
  instead. Fixes are pushed only where `gh` reports write permission, never force pushed and never
  merged. The new `no-pr` argument keeps every fix a local commit.
- **`/audit-fix continue`** takes an unfinished queue up again: bugs still to fix, a parked one once more,
  and a fix that waited for a pull request that has now merged. `pipeline queue` prints the queue and
  the next command, and `pipeline queue skip`, `pause` and `stop` are the ways out of it.
- **What it costs:** every bug on STANDARD or DEEP pays for a fix audit, a regression review and an
  architect review of its own, which a batch shared. The audit itself still runs once.
- `pipeline record L3` takes `--queue <N>` and refuses a P1 or P2 in `to_fix`; `pipeline record L5` of a
  fix run or a deferred run needs `--test-cmd`. A run that an older version opened finishes under its
  own rules. P3 findings are deferred as before and fixed together by the deferred pass, which queues
  the P1 and P2 findings of its pool.
- **A refused push does not stop the queue.** `pipeline queue hold <id> --reason "<why>"` sets the fix
  aside, the next finding is taken, and `continue` offers it again. `queue check` prints that command
  as `if_refused` beside the ones that publish.
- **What is refused before it can be published:** a branch whose name a shell would read as more than a
  name (`$`, `;`, a quote), since the printed commands name it; and closing a fix run whose commit was
  made on another branch, or that rewrote the commit the fix started from.

**A hunt's auditor brief now carries every bug already fixed in its files.** `bugs brief --files`
tells the RE-call reader how many whole files the scope holds and accepts a block of up to 4000
characters per file. In a whole-file scope every remembered bug matches at `file_only` with no
way to rank one above another, so the reader's fixed bound of five dropped the rest by id order
and said nothing: a rerun of one RE-call batch saw 5 of 18 records, and 1 of the 5 bugs its first
hunt fixed. This needs the RE-call reader that takes `whole_files`; with an older reader installed
the brief reports memory unavailable, so install that reader first.

**One audit of someone else's repository no longer stops the bug ledger from closing every other
run.** `bugs resolve` reported a run on a repository of no allowed owner as `unknown` and exited
3, the code that says GitHub did not answer, so an hourly worker that runs `bugs relink` and
`bugs record-unlinked` only after exit 0 never ran them again: on one machine 49 runs had piled up
in `pending/` by 2026-12-24, 16 days after the first such run. These runs are now listed under
`foreign`, still go stale, and exit 0. Exit 3 is left for a run GitHub could not answer for.

**`bugs relink` now writes the rows of a run whose own commit reached the default branch.** When
the commit was merged without a squash, the evidenced row got the same id as the unlinked row it
replaces, so the ledger dropped it as already there. The run was still reported as linked and
moved to `recorded/`, and its fixes stayed `claimed`. The new row now takes the next free ordinal
(`...:BUG-001~2`) and names the old one in `supersedes`, so each fix still counts once.

## [0.20.0] - 2026-12-15

**Upgrade note: reinstall every client, and route the edit tools in Claude Code.** After `pip
install -U cca-audit`, run `cca-audit install`, `cca-audit install-codex` and, for opencode,
`cca-audit install-opencode`: the `/audit-fix` command, the agents, the guards, the red proof tool
and the Codex skill changed in this release. In Claude Code the commit guard now also judges edits,
so register it for the edit tools too: `cca-audit install --print-hook` prints the settings entry,
and until it is there `install` warns and edits are not judged. Expect STANDARD and DEEP runs to
park more P2 and P3 fixes, since each one that changes code now needs a red proof.

**A parked fix no longer blocks the proofs of the others.** A fix parked and reverted stays listed
in L4, so when it shared a file with a live fix Step 5.6 asked it for a `RED` proof it could not
have, and a run with one parked finding could not finish. `tautology verify --proof ...
--parked-fix FIX-ID --record` now records the live proofs and names the parked fix and its finding
in L5.6. It refuses while a code file the parked fix lists changed and no fix proved `RED` lists
that file. The architect no longer counts a finding parked there as an orphan, and returns REVISE
when a hunk of its fix is still in the diff. `--parked N` given with `--proof` was ignored; it is
now refused.

**Every fix that changes code needs a red proof, whatever its priority.** Step 5.6 asked a
`RED` proof only of CONFIRMED P1 findings, so a run whose findings were all P2 or P3 recorded
`verify --no-proofs` and reached the architect with no test that ever ran the changed lines. A
DEEP run of 2026-12-14 shipped two P3 fixes that way, and one of them was wrong. Now, on STANDARD
and DEEP, `tautology verify --record` reads the fix diff and refuses while any fix that changes
more than comments, docstrings or prose has no `RED` proof keyed by its fix or its finding, and
it names the fix. A fix that cannot fail before it lands, such as a pure refactor, is parked.
The Qwen worker's proof recording goes through the same check.

**The Codex skill reads your own `references/local.md`, which no install overwrites.** An
instruction added by hand to the installed `SKILL.md` (where a project's tests run, for example)
was replaced by the next `cca-audit install-codex`, with only a `.bak` left behind. Now the skill
tells Codex to read `references/local.md` beside it when the file exists and to follow it, the
install keeps that file byte for byte, and an install whose package would ship a file by that name
is refused.

**Only the fixer agent edits the code under an open run, and the guard enforces it.** In an
opencode run of 2026-12-13 the orchestrator applied the fix itself with its own edit tool, and
nothing refused it: the pipeline said one fixer agent per fix, but no guard held it, in Claude
Code either. Now a new `fixer` agent (`cca-fixer.md`) applies each fix, test repair and Step 5.4
repair, and the commit guard, wired by `--print-hook` to `Edit|Write|MultiEdit|NotebookEdit`
too, refuses an edit outside `.claude/audits/` that is not the fixer's, one made before L3, and
any edit of a no-fix or paused run. Claude Code tells the guard which agent called by the
payload's `agent_type`, absent for the session's own calls; opencode's plugin passes the calling
agent for its `edit`, `write` and `patch` tools. `install` warns when the guard is registered
without the Edit matcher. Codex keeps the rule in its skill's prose; no guard reads its edits.
A shell command that writes a file is not read by either guard.

**`/audit-fix` runs in opencode, with its agents and its gate.** `cca-audit install-opencode` now
also installs the full pipeline: the `/audit-fix` command, which reads the same `audit-fix.md`
Claude Code runs; the thirteen agents as opencode subagents (`cca-<role>`), without the edit, Code
Mode and nested subagent tools their Claude Code versions never had; a `cca-fixer` agent; and a
`cca-gate` plugin. The plugin hands every shell and subagent call to Claude Code's own guards, so
a `git commit` is refused while the run owes a layer and an L1 auditor launched without the brief
is refused; and when a session ends its turn with the run open, it sends the stop guard's reason
back as a message, as the Stop hook does. A command is judged as bash and as PowerShell, since
the plugin cannot know opencode's shell before the call. `pipeline start` takes `--client
opencode`, and the stop guard lets go of an unowned run of another client found below the
session, in both directions. Any model opencode reaches can run it, OpenRouter's included, and
`opencode.jsonc` can give the verifier and the architect another model than the auditors. See
`docs/opencode.md`.

**`/cca-lite` runs CCA in opencode with one agent, through the same gate.** `cca-audit
install-opencode` copies the command into `~/.config/opencode/commands/` (or `--target`, such as a
project's `.opencode/`). It runs a new pipeline tier, LITE, made for a single agent on a small
local model: there is no fp-check and no architect, so the gate leans on the tools instead.
`pipeline record L2.5` runs again the `check` claim or `repro` test each CONFIRMED and
FALSE_POSITIVE row names in `settled_by`, and refuses the record when the tool's verdict differs
or no tool is named; DUPLICATE is refused. A LITE run owes L5.4 and L5.6 when it fixes and no L6,
and `tautology verify --record` refuses it until every planned fix, P2 included, has a RED proof.
LITE starts in DIFF mode only and dispatches no auditors. Its false positives never become
suppressing records, since those need an architect's ACCEPT. See `docs/opencode.md`.

**`bugs brief` without `--root` no longer crashes.** `python -m cca_checks bugs brief --files F`
falls back to the ledger when the RE-call reader is absent, and that fallback read the
repository from `--root`'s origin while `--root` was still unset, so the command stopped with a
`TypeError`. The default is now resolved once, to the working directory as the help says: the
brief prints the ledger's prior fixes for the working directory's repository, or the unavailable
form when it has no origin.

## [0.19.0] - 2026-12-11

**Upgrade note: reinstall both clients.** After `pip install -U cca-audit`, run `cca-audit
install` and `cca-audit install-codex`: the `/audit-fix` command, three agent prompts, the
red proof tool and the Codex skill changed in this release.

**The fix audit's sibling sweep stops at one hop.** A sibling site found from the original fix
is still a hit the run fixes or disposes of, but a sibling fix no longer starts a sweep of its
own: a call head that only a fixed sibling's line had is no pattern of the fix, and the sites it
matches are listed under `siblings.beyond` with `"hop": 2` and the sibling they came from. They
owe no disposition, `fixaudit record` writes each to `runs/<run_id>/fixaudit-backlog.json` with a
reason naming the hop, and it refuses while the fixes edit one. Before, a sibling's file joined
its fix's `files`, so its removed lines gave the next check new patterns and new hits; on a
marimo run each sibling fix fed the next sweep.

**The red proof of an access-control fix must request the real route, as a second user.** A
test that calls the handler directly passes with and without a check that lives in the route,
its middleware or its decorator, yet L5.6 counted it RED. `tautology verify` now finds the run's
`access-control` findings from its L2 and L4 and holds their proofs to more: each declares
`--route`, `--intruder`, `--owner` and `--control`; the refusal test's source must name the route
and the intruder, the control's the route and the owner; and the control, the owner's same
request, must pass against the pre-fix and the fixed code. A proof that falls short, a target
with no route harness included, reads the new verdict UNPROVEN, which fails L5.6 as INCONCLUSIVE
does. `runs/<run_id>/L5.6.json` keeps the four values. Step 4, Step 5.6, the architect gate, the
security auditor and the Codex skill ask for the same proof.

**The installer sees a guard that a dispatcher script runs.** A hook that runs one script,
which runs the commit guard among others, now counts as registering it. Before, `install`
warned that the guard was not registered, and adding the printed hook ran it twice per call.

**Codex assigns a separate fixer to each planned fix.** Fixers for disjoint files can run in
parallel. Fixes that share a file run in sequence so each fixer sees the preceding edits.

**Codex audits checkpoint each Layer 2.5 finding.** A platform interruption leaves pending
checks and completed evidence in the run. Independent checks can finish, and a required
blocked check pauses the verification gate. Status and resume return the saved checkpoints.

**The fix audit is scoped to the run's own diff, and what lies outside goes to a backlog.** A
fix audit finding on a line the run changed (a hunk of the whole fix diff against `prefix_tree`,
context included, or a listed sibling site) is now fixed in the same run whatever its priority:
a CONFIRMED P3 there blocks L5.4 and counts toward the 3-cycle cap like a P2, and only P1 and P2
repairs owe a red proof. `fixaudit record` refuses a CONFIRMED row anywhere else and asks for
OUT_OF_SCOPE; those rows are written to `runs/<run_id>/fixaudit-backlog.json` and listed in the
report and the commit's `Backlog:` lines, never in `Deferred:`, so they reach neither the loop nor
the deferred pass. The A11.2 rerun showed why: P3s in the run's own new code were deferred and
older code beside each fix was audited again, so the loop never ended.

**A run closed before 0.18.2 now offers its parked findings to the deferred pass.** 0.18.2 put a
parked finding in the pool only while `pipeline close` wrote the summary, and close deletes the
run state it reads, so an older run's summary kept them out of its pool and counted them in
`human_pending`, which held its offer at SKIP for good. `pipeline deferred`, `--write` and `start
--mode DEFERRED` now add them each time they read a summary without `prior_attempts`, from the
ledger's parked rows and the run's stored L4, and take one per parked fix off `human_pending`;
the stored file is not rewritten. Such a run's parked rows predate `attempts`, so until each is
appended again with them, that run alone is refused with the reason, and other runs still load.

**A deferred run gives a finding its parent parked one more repair cycle, not three.** The
cap restarted at zero in the deferred run, so a finding parked after three confirmed cycles
could go through three more. `fixaudit_record.caps` now gives each finding in the parent's
`prior_attempts` a cap of `CARRIED_CAP` (1); after it, the finding is parked and left to a human.

**Step 4 of `/audit-fix` gives each fix its own fixer agent.** It named no dispatch, so one
agent could take a whole cluster of fixes while every other fix waited on it. Fixes whose files
do not overlap now get parallel agents in one message; fixes that share a file get one agent
each, run one after another.

## [0.18.2] - 2026-12-09

**0.18.1 was tagged on GitHub but never published to PyPI;** its publish run was cancelled
so this change could join it. Upgrading from 0.18.0 to 0.18.2 brings both releases' changes.

**A finding whose fix was reverted after three failed attempts goes to the deferred pass, with
a brief of those attempts.** It used to be parked as `UNCERTAIN → human`, counted in
`human_pending`, which made the deferred pass recommend SKIP, and its record of what had failed
was lost with the run's `FIX_JOURNAL.md`. In a first run the parked outcome row now carries
`attempts`, that fix's journal rows; `pipeline close` puts the finding in the pool with them as
`prior_attempts` and refuses while a parked row gives none. `pipeline deferred --write` hands them
to the deferred run, whose fixer and architect must read them before trying again. A finding
parked in a deferred run still goes to a human: no run is offered a third pass.

## [0.18.1] - 2026-12-09

**The command names the agent type behind the STAKES and DAT auditors.** A hunt that found no
`stakes-auditor` agent type ran Agent 7 on `security-auditor` instead of the `bug-auditor` its
`subagent_type` line names. `audit-fix.md` now says that no separate type exists for Agents 7
and 9, that both run on `bug-auditor`, and that no other type is substituted.

**The pipeline guard judges text that names a commit where it runs, and only text that can
run.** When the walk found no commit but the command named `git` and `commit`, the guard judged
it from the session's directory, worktrees nested in it included, so `cd <another repository>
&& python - <<'EOF' ...` was refused for a run the command could not touch. It now judges such
text from the directory the walk had reached there. The word check also no longer reads text
that only `cat`, `tee` or `echo` receive with literal words (`cat > notes.md <<'EOF'`), since
those run nothing; a pipe into a shell, a script written and run in one command, `python`,
`xargs`, `trap` and expansions such as `${X@P}` are still judged.

## [0.18.0] - 2026-12-09

**Upgrade note: reinstall both clients, and add the `Skill` matcher.** After `pip install -U
cca-audit`, run `cca-audit install` and `cca-audit install-codex`. The pipeline guard now also
judges `Skill` calls: compare your PreToolUse hook entry with `cca-audit install --print-hook`
and add `Skill` to its matcher, or the argument check below never runs.

**A handled exception in captured output no longer turns a red proof INCONCLUSIVE.**
`tautology verify` searched all of pytest's output for `AttributeError`, `ImportError` and
the like, so a fixture that logged a handled exception made a test that reached its failing
assertion read INCONCLUSIVE (issue 145). The verdict now comes from the proof test's own
`failure` or `error` element in pytest's JUnit report; captured stdout, stderr and log
sections are not read. A test whose own failure is a missing symbol is still INCONCLUSIVE.

**The repro and property checkers run the project's own interpreter too.** `repro` and
`properties` launched pytest with the interpreter running CCA, as the red proof did before
0710c9e, so a test importing the project's package failed at collection and its claim went
UNCERTAIN. All three now take the interpreter from one place, `cca_checks/interpreter.py`:
`CCA_TARGET_PYTHON`, else the project's `.venv` or `venv`, else CCA's own. A property test
still imports `cca_checks.properties` there, from CCA's package directory appended after the
project's own packages. The red proof refuses to run from a copy without the package, rather
than choose an interpreter itself. Tests: `tests/test_target_interpreter.py`.

**A Skill call starts `/audit-fix` only with the arguments it was given.** When the command is
written into a prompt rather than typed, the orchestrator relays it to the `Skill` tool, and the
relay can drop an argument: on 2026-12-09 three hunts were given `/audit-fix hunt
src/mutmut/reachability.py no-fix bugs`, and one called the skill without `bugs`, so its run
(20261208T231941Z) recorded `"profile": "full"` and dispatched the doc and perf auditors. The
pipeline guard, wired to the new `Skill` matcher in the `--print-hook` snippet, compares the call's
arguments with the `/audit-fix` line of the prompt that started the turn and refuses a mismatch,
naming the arguments to pass. Order and path spelling do not count; a prompt with no such line is
not judged. Tests: `tests/test_audit_fix_args_guard.py`.

**A no-fix run's findings are fixable by a deferred pass, without a second audit.** A no-fix
run now pools every finding its L2.5 CONFIRMED as well as those it DEFERRED (it has no L3, so
none of them was fixed), and `pipeline deferred` and `pipeline start --mode DEFERRED` take that
pool. Before, the deferred pass refused any no-fix parent, and a CONFIRMED finding never reached
a pool, so fixing what a no-fix run found meant auditing the same code again with fresh auditors.
`no-fix` still forbids editing in its own invocation: it reports the offer and asks nothing. A
pool holding a P1 is always recommended RUN. Tests:
`test_a_deferred_run_follows_a_no_fix_run_and_takes_its_confirmed_findings`,
`test_a_no_fix_run_is_offered_its_deferred_pass`.

**The red proof runs the project's own interpreter.** Step 5.6 ran pytest with the interpreter
running CCA, so a proof test importing the project's package failed on ImportError and read
INCONCLUSIVE although it was red (mutmut deferred run 20261209T003907Z). It now uses
`CCA_TARGET_PYTHON` when set, else the project's venv at `.venv` or `venv`, else CCA's own
interpreter. Tests: `test_a_proof_runs_under_the_projects_own_venv`,
`test_a_proof_runs_under_the_configured_interpreter`.

**fp-check holds a default to its documented value.** A value the docs or sibling code state for
the same setting (the parser's default for the same key) is part of the contract, so a default
that differs from it is CONFIRMED even when every current caller passes the value explicitly,
instead of going to the design lane (owner ruling 2026-12-08). Test:
`test_fp_check_holds_a_default_to_the_value_its_docs_and_siblings_state`.

**Tenant and identity code dispatches the STAKES auditor.** `domains` sets `RUN_STAKES` on the
words tenant, principal, authorize, permission, ACL, RBAC and impersonate (and their
`_id`-style forms), and Agent 7's scope now checks a tenant or identity binding where it is made.
In seven seeded hunts of one file a dropped tenant check was raised in all 3 runs that dispatched
STAKES or DAT and in 2 of 4 that did not, each time by the security auditor alone. "identity"
alone is left out: it names embedder identities as often as principals. Cost: STAKES now runs on
most multi-tenant code (on RE-call's `recall/` package, 217 of 329 files against 139 before), and a DIFF run whose diff holds one of these words is
DEEP, as an `*auth*` path already made it.

**The domain flags come from a command, not the orchestrator's reading.**
`python -m cca_checks domains <files>` (a hunt) or `domains --diff <REV> <files>` (any other run)
applies Step 0.5's path lists and content patterns and prints `RUN_STAKES`, `RUN_NUM`,
`RUN_DAT`, `RUN_DEP` and `RUN_DEPLOY` with the hit that set each. Step 0.5 uses them as printed:
a run may raise a flag, with the file and reason in its report, and never clears one. Four hunts
of one unchanged file (2026-12-07), with the flags judged, dispatched the STAKES scope in three
and not in the fourth.

**A P3 that claims a behaviour change is verified, not deferred unverified.** On STANDARD and
DEEP, L2.5 now sends to `fp-check` every P3 whose `defect_class` is not `performance`,
`test-weakness`, `doc-drift`, `duplication` or `maintainability`, and `pipeline record L2.5`
refuses a `DEFERRED` P3 of any other class. A confirmed P3 is deferred at L3, so the deferred
pass fixes it. FAST is unchanged. `fp-check` now judges a missing check against the code's own
stated contract rather than only today's callers, and sends a defect that no contract covers and
no caller reaches to the owner as `UNCERTAIN` with `"lane": "design"`, never `FALSE_POSITIVE`.
In four seeded hunts of one module (2026-12-07), 11 planted bugs were missed across the runs:
8 were rated P3 and deferred unverified (7 of them in a class now verified), 2 were refuted
because the only production caller could not reach them, and 1 was never raised. Whether the
verifier now confirms them is not yet measured.

**A bug profile runs only the auditors that find provable bugs.** `/audit-fix ... bugs` (and
`pipeline start --profile bugs`) dispatches the code, bug (with its STAKES and DAT scopes),
security and env auditors, and skips the performance, documentation, numeric, dependency and
deployment auditors. The tier is unchanged. In a four-round convergence experiment on one
module (2026-12-07), every one of the 9 bugs given a failing test, and every one of 8 seeded
bugs caught, was raised by an auditor this profile keeps. The run summary records the
profile, and a Codex run must list exactly these roles.

**A deferred pass after a hunt asks whether a finding is known upstream, not whether it is in
the diff.** A hunt audits whole files, so its `base_commit` is only where it started, and the
deferred pass's scope check (b″) refuted every finding it deferred as out of scope. After a hunt,
D.4 now runs the hunt's upstream check (b′) instead, and a finding already reported upstream is
DUPLICATE with the URL that was read. `pipeline deferred` prints the parent's `mode`, and
`pipeline record L2.5` refuses an `out_of_scope` false positive in a deferred run that follows a
hunt.

**A hunt is offered its deferred pass, as any fixing run is.** After a hunt closes,
`pipeline deferred` now offers the pass over the findings it deferred, and
`pipeline start --mode DEFERRED --from <hunt run>` takes that pool. Before, a hunt's pool was
listed and refused with "deferred passes over hunt runs are out of scope". A `no-fix` hunt is
still never offered one, as a `no-fix` run of any mode is not.

**An L4 entry is read by its findings, never by its fix id.** An entry that lists its findings as
`finding_ids` now builds one ledger row per finding, as `findings` already did. An entry that
names a fix but no finding (`{"fix_id": "TESTS", "finding_id": null}`) is now refused by
`pipeline record L4` instead of being read with its fix id as the finding. Before, both reached
the bugs ledger as one row keyed by the fix id, with no description, and the findings the fix
answered got no row: 24 such rows were found on 2026-12-05.

**A Codex dispatch receipt names the thread that checked it.** `pipeline check-dispatch` now
records `CODEX_THREAD_ID` as `session` in `dispatch-<role>.json` when Codex sets it. A
SubagentStart hook receives the same thread as `session_id`, so it can tell which open run
launched an auditor; RE-call's auditor-brief hook uses it to apply the memory holdout to that
run alone, where it used to vote across every open run in every worktree. L1's receipt check is
unchanged: it compares the fields it always did.

## [0.17.2] - 2026-11-26

**Upgrade note: `pip install -U cca-audit` is enough.** No installed skill, hook or tool file
changed, so `cca-audit install` and `cca-audit install-codex` are not needed for this version.

**An unreadable fix audit pass file is refused, not a traceback (DAT-001).** When a kept
`fixaudit-pass-<k>.json` cannot be read, `tautology verify --no-proofs --record` and
`fixaudit record` now refuse with exit 2 and name the file, like a pass file that is not JSON, and
record nothing. Before, the OSError escaped and the command ended in a traceback.

## [0.17.1] - 2026-11-26

**Upgrade note: reinstall both clients, and expect three stricter gates.** After `pip install -U
cca-audit`, run `cca-audit install` and `cca-audit install-codex`. A run already open may now be
refused at L5.4 or L5.6: revert the fixes of a parked finding, pass the fix audit proofs with
`--proof`, or, when `fixaudit record` says a kept pass names a fix L4 no longer lists, list that
fix again in L4 with its files and record L4, Step 5 and L5.4 again.

**Parking acts on the original finding (STAKES-002).** `fixaudit record` refuses while any fix of
a parked finding is still in the tree, a fix whose rows a later pass resolved included; a file a
live fix also lists may keep hunks once the parked rows are re-verified `RESOLVED`. Before, only the
fix of each unresolved row had to be reverted, so a `RESOLVED` pass after the cap kept the fix.

**`tautology verify --no-proofs` refuses while a fix audit repair owes a proof (DOC-002).** Every
CONFIRMED P1 or P2 of a kept pass whose fix is still in the tree owes a proof against its pass
snapshot; `--no-proofs` names those `FA-<k>-<n>` ids and refuses. It decides from the tree, so a
journal row cannot excuse a repair, and a reverted fix owes nothing whichever cap parked it. The
0.17.0 entry listed DOC-002 as parked for a human; this settles it.

## [0.17.0] - 2026-11-23

**Upgrade note: reinstall both clients.** After `pip install -U cca-audit`, run `cca-audit install`
and `cca-audit install-codex`. Runs started by this version owe L5.4, and a Codex skill left from
0.16.0 has no Step 5.4, so it cannot record that layer.

**Upgrade note: the commit guard now covers the PowerShell tool.** Run `cca-audit install`, then
replace the guard's entry in settings.json with the output of `cca-audit install --print-hook`: its
matcher becomes `Bash|PowerShell`. `install` warns about an entry still wired to Bash only.

**The commit guard judges a command the way the shell would run it.** It no longer matches a regex.
It parses bash and PowerShell and walks the command over every path it can take, to find each
directory a `git commit` in it could run in: through `cd`, `pushd`, `env -C`, `git -C`, functions,
`eval`, command substitution, `bash -c`, `sh -c` (read both as bash and as dash) and variables.
A value the walk cannot model (written by arithmetic, `read`, `printf -v`, a prefix assignment, an
unexported name in a child shell) is unknown, and a commit in an unknown directory is judged against
every open run. A wildcard in a `cd`, `pushd`, `git -C`, `env -C`, `pwsh -WorkingDirectory` or
Set-Location target, or in the program word, is expanded as the shell would expand it
(case-sensitive in bash, not in PowerShell), reading or checking at most 4,096 directory entries
per command; past that, when the pattern names several paths, or after the command sets `set -f`,
a glob `shopt` or `GLOBIGNORE`, the directory is unknown. Text that names `git` and `commit` but that no modelled command runs is judged
inside the session checkout. A 45 s watchdog refuses a command it could not judge in time while a
run is open; the hook timeout stays 60 s. Ordinary commands are not refused, but with a run open
`git $unknown` is, since its subcommand may be `commit`.

**Known gaps.** Five constructs still commit unjudged, three of them weaker than the 0.16.0 guard;
[limits](docs/limits.md) lists them. Fixes proposed by the audit, for the follow-up: a child shell
should see every parent name as unknown and every function as possibly defined, instead of tracking
exports; a merged state should mark the `pushd` stack unknown instead of empty; `pushd` and `popd`
should fail in the dash reading.

**Fix audit layer, L5.4.** A run's own fixes are now audited before it commits. Runs started by
this version owe L5.4 after L5 on every tier; a run started earlier keeps its old requirements.
`pipeline record L3` stores `prefix_tree`, the tree before any fix, and `python -m cca_checks
fixaudit check` writes the deterministic report over the fix diff from it: a sibling sweep (every
other site of a pattern a fix changed, each to be disposed), new mechanism flags (process launch,
lock, timeout, parser, file write, and shell rows) that need a `failure_test`, and a size check
against a threshold of 140 changed lines set from past fixes. On STANDARD and DEEP an auditor pass
over the fix hunks is verified and kept per pass; a confirmed P1 or P2 sends the fix back to L4
under a 3-cycle cap counted in code (`fixaudit journal`). `fixaudit record` records L5.4 only when
every check holds. Verdicts go to their own append-only `.claude/audits/FIXAUDIT_LEDGER.jsonl`.
The prefix tree and each audited tree are pinned under `refs/cca/<run_id>/` until the run closes
or aborts. Design: `docs/superpowers/specs/2026-11-22-fix-audit-loop-design.md`; files:
[configuration](docs/configuration.md#fix-audit-files-l54).

**Fixes from the fix audit layer's own DEEP audit (#136).** `out/L5.4-siblings.json` now has the
shape `{"run_id", "hits", "skipped"}`: `fixaudit record` refuses a file without this run's id, so
an earlier run's dispositions clear nothing. Only the hunks holding U+FFFD are dropped from the fix
diff; skipped paths are printed, and a skipped non-test path needs a reason under `"skipped"`.
`FA-<k>-<n>` proofs no longer mark a run's proofs orphaned in the bug ledger. The repair cap counts
the larger of journal rows and distinct audited trees of kept passes, so a run that never journals
still reaches it. `fix_size_q3.py` counts only non-merge CCA fix commits. Parked for a human:
`tautology verify --no-proofs` can still record L5.6 for a run with fix audit repairs (DOC-002).

**Fixes from the CCA self hunt (#131, #132).** 27 defects in `cca_checks` itself, plus 7 that the
audit of those fixes found in them. Among them:
ledger writes survive a lone surrogate and a torn last line and append under a lock; `tautology
verify` refuses to run again after an interrupted restore, times out a hung proof as INCONCLUSIVE
and refuses a snapshot older than the open run; `verify --no-proofs` counts CONFIRMED P1s from the
stored L2 and L2.5 as well; a pyright silence no longer refutes a file with a `# pyright:` comment;
`git` and `gh` are never resolved from the working directory; installers keep numbered `.bak.N`
backups instead of overwriting one.

## [0.16.0] - 2026-11-12

**Upgrade note: the TypeScript backend needs its own toolchain.** Nothing changes for Python or
Rust, and no prompt file changed since 0.15.0. To have `.ts` findings settled rather than
escalated, install Node, `npm install -g typescript@6.0.3` and `pip install 'cca-audit[typescript]'`;
`npm` must be on PATH, because the global package is found with `npm root -g`. Without them every
TypeScript claim escalates to `UNCERTAIN`, as before this release, and `capabilities` says why.

**TypeScript backend for `definedness`, `type` and `nullability`.** `.ts`, `.tsx`, `.mts` and
`.cts` files are now settled from the compiler's own diagnostics
(`cca_checks/languages/typescript.py`, `cca_checks/tsc_check.py`, `cca_checks/ts_probe.js`).
TypeScript major 6 is supported (6.0.3 is the install and CI pin) and any other major gives
`UNCERTAIN`; the major is read from the global package's `package.json` before anything runs, so
`capabilities` reports a TypeScript 7 install as unavailable. Install with
`npm install -g typescript@6.0.3` and the `typescript` pip extra; `CCA_TS_TIMEOUT_S` (default 600)
bounds each run. `taint` and `clock_leak` still escalate. Refutation is blocked by suppression
directives and environment diagnostics, for `type` and `nullability` claims also by `any`, type
assertions and implicit-any, and for nullability by index access. `.d.ts` claims never refute, and
a repository without installed dependencies can confirm but rarely refute; see
[limits](docs/limits.md).

**Blind spots closed before release.** Destructuring that reads by position or key
(`const [u] = items`, `[u] = items`, `const { alice } = m` on a `Record`) counts as index access,
except a position inside a tuple's fixed length, so `useState` pairs stay refutable. A name whose
declaration outside the span is an assertion (`const app = el!`) or an index read blocks
refutation where it is used, and a definite assignment (`let n!: number`) also blocks
`definedness`. A `definedness` refutation is withheld when the file imports a member its module
does not export (TS2305 and its family), and a `definedness` confirmation when the program has an
"install type definitions" diagnostic (the TS2580 family). Not closed: a missing member re-exported
through another file reports its error in that file, so a `definedness` claim at the use site can
still be refuted. Also not closed, both listed in [limits](docs/limits.md): nullability refutation
trusts the compiler's narrowing of a property across an `await`, a mutating call or a getter read
twice; and a name whose declaration the compiler rejected (a TS2322 on `const user: User = find()`),
or an import whose missing member a `@ts-ignore` hides, is trusted where it is used. An unresolved side-effect import withholds a `type` or `definedness`
confirmation, in the claimed file for any specifier and program-wide for a package specifier.
`moduleDetection`,
`allowImportingTsExtensions` and `rewriteRelativeImportExtensions` are now copied from the repo
config. The `@types` check walks to the filesystem root when there is no `.git`, and a dependency
section that is not an object counts as unreadable instead of crashing the CLI.

## [0.15.0] - 2026-11-04

**Upgrade note: install the package and the prompts together.** `record L2` now refuses a finding
without a `defect_class`, and the prompts that ask auditors for one ship in this release. After
upgrading, rerun `claude-code/install.sh` for Claude Code and `cca-audit install-codex` for Codex;
a run whose prompts predate 0.15.0 is refused at L2. A run that recorded L2 before the upgrade
still finishes.

**Ledger rows carry the defect class.** A bug row records `defect_class` and
`defect_class_reason` from L2 (a value outside the list is dropped), and a row recorded before
classes existed takes one from `~/.claude/cca-bugs/defect_classes.jsonl`, projected at read time
by `cca_checks/bugs/class_log.py` like recovered anchors; `bugs.jsonl` is never rewritten. A
finding the file classes twice, differently, takes none. The keys are written only when a row has
a class, so unclassed rows and their memos stay byte-identical. The RE-call contract copy moves to
57e1d599 (RE-call #1182), whose `recall_record.v1` accepts the two keys as optional; on RE-call
before #1182 the memo loader would skip every classed memo, so install #1182 before rerendering.

**Every L2 finding names one of 20 fixed defect classes.** The free-text `category` (830 distinct
values over 1,076 confirmed RE-call findings, measured 2026-11-04) could not be counted across
runs. Findings now also carry `defect_class`, one of the list in `audit-fix.md` § Defect classes
(`secret-exposure` to `maintainability`, in precedence order, plus `other` with a required
`defect_class_reason`), and `category` stays as the slug dedup, false-positive matching and the
scorecard key on. `record L2` refuses a finding without a valid class
(`layer_outputs.l2_defect_classes`); re-reading an L2 stored before this does not, so a run in
progress still finishes. The nine L1 agent files list the field, L2 consolidation keeps the
earliest class in precedence order, scorecard rows carry it, and the deferred pass assigns one to
a pool recorded without.

## [0.14.0] - 2026-11-04

**L1 findings say whether the prior-bugs brief led to them, and about one DIFF run in three runs
without the brief.** Each L1 finding now carries `memory_ids`, the record ids from the brief that
led to it (`[]` when none), and `memory_how`. The nine L1 agent files explain what the brief's
records are and say that a finding without memory is exactly as valid as one with it; L2
consolidation takes the union of `memory_ids` in every merge. `summary.json` gains
`memory_attribution`, the citing findings counted by L2.5 verdict plus `missing`, `malformed`,
`unlisted` (per finding) and the distinct `cited_ids` and `unlisted_ids` (null when there was no
brief, outside DIFF, or in a holdout run), and `memory_arm`;
hosted runs record in `prior_brief.ids` the record ids the hosted block actually printed. The
holdout, `cca_checks/bugs/holdout.py`, picks a DIFF run when `int(sha256(run_id), 16) % 3 == 0`
and renders its brief in the empty no-match form, with `memory-arm.json` recorded in both arms;
a `bugs brief` given no run directory (no `--out`) applies the same rule to the DIFF run open at
its root.
It is off unless the environment sets `CCA_MEMORY_HOLDOUT=1`; it exists for the pre-registered
measurement `docs/preregistrations/2026-10-31-auditor-memory-holdout.md`. Codex runs that opt in
also need RE-call's auditor-brief hook from GiulioDER/RE-call#1107 deployed, or their holdout
auditors still receive memory from RE-call's SubagentStart hook. `benchmarks/harness/memory_gap.py` reports confirmed L1
findings per run with and without a brief and by assigned holdout arm, with the Welch 95%
interval of the arm gap, selecting runs by time (dispatch receipts), not by run-id text; `--root`
is repeatable and `--rows` prints the included runs. The effect is pre-registered and unmeasured.

**`bugs brief` builds the Step 1 brief locally, the same way in Claude Code and Codex.** It runs
RE-call's shared auditor-brief reader, installed by the operator (`~/.claude/hooks/recall_hooks`,
or `CCA_RECALL_ROOT`) and never imported from the audited checkout, and prints the bugs and
owner-accepted lessons at the changed files. It writes `local-prior.json`, the receipt the L1
gate checks, and says when the reader is unavailable, which is distinct from no matches. The
Codex `auditor-memory` skill passes the same brief into Codex L1 dispatches.

**Old ledger rows get code anchors from evidence on disk.** `python -m
cca_checks.bugs.recover_anchors` recovers a row's place from its archived L2 and L4 files and
local git objects, with the symbol taken from the archived input tree; `python -m
cca_checks.bugs.recover_git_anchors` recovers it from the finding's own fix commit, when the
original finding names the file, or a definition that alone changed in it. Neither infers a
run, line, severity or proof, ambiguous names grant nothing, and only `anchors.jsonl` is
appended, with `--write`.

**The L5.5 differential reviewer checks a formatting-only claim syntactically.** For a hunk
claimed to be formatting only, `cca-differential-review` runs `difft --check-only --exit-code` on
each changed region, with the Step 4 snapshot as the pre-fix side. Exit 0 is evidence for SAFE;
it is never a merge gate, and without `difft` installed the agent says so.

**`python -m cca_checks qwen-tests` runs bounded remote tests and checks their signed
receipts.** `prepare` writes a deterministic, size-bounded request, the operator's worker runs
the tests, and `verify` accepts a result only with a valid Ed25519 signature over the current
tree. The audited repository is never executed on the client, and the endpoint and public key
come from the operator's configuration, never from repository text. Signature checking needs
the new `remote-tests` extra; the base install stays dependency-free.

**`recover_git_anchors --leading-stem` anchors multi-file fixes whose summary names the file.**
On 2026-10-29, 557 unanchored rows came from fixes that changed two or more production files, so
no existing rule could place them. Many summaries open with the module they are about
("crypto_payment TOCTOU race", "whale_loser Decimal.ln() crash"). The new opt-in rule anchors the
one changed source file whose name stem is that leading word, at file level with no symbol, under
the provenance method `git-leading-stem-file`, after the bullet and single-file rules have
refused the row. Generic stems, words under four characters and non-source files are refused.
On 128 already-anchored multi-file rows it picked the anchored file 121 times (0.945; the
single-file rule scored 0.920 on the same kind of check); it is expected to place about 81 of the
557. `--write` is gated on the ranking reader, as for `--single-file`. The checks the two
file-level rules share now live in one place, with the single-file rule's behaviour unchanged.

**The hosted PRIOR BUGS block ranks a file-level record as the local brief does.** RE-call's
matcher reports a record anchor with no symbol as `symbol_changed` against a file-level query
whenever the file's hash differs, so a file-level record (1,042 of the ledger's rows are anchored,
many at file level) ranked above records anchored at a real symbol. RE-call's local brief stopped
doing that in RE-call #1063 and #1067. `prior.select_records`, `block_counts`, the block's
`[match: ...]` label and `select_lessons` now do the same: the best per-anchor match decides, a
symbol-less anchor counts as `file_only` at best, and within a level a record decided by a symbol
anchor comes first. The run summary's `prior_block` counts therefore agree between the hosted
and the local path; a module-level record that used to count as `symbol_changed` on the hosted
path now counts as `file_only`. RE-call's matcher, and so the PRIOR_FP suppression, is unchanged.

**The bug ledger and the records envelope read dates as RE-call does.** `match_fp.ledger_facts`
now dates a local retraction by the UTC day, as the matcher already did, so a host past midnight
locally no longer puts a retraction dated the next UTC day in effect early. `envelope.expired`
reads `valid_until` only as `YYYY-MM-DD`, RE-call's format; a time, an offset or trailing text,
which RE-call reports unreadable, now counts as lapsed instead of current. Both were left open by
#98.

**`bugs relink` links stuck runs to the squash merge that carries them.** A squash merge keeps
each original commit as a `* <subject>` section followed by that commit's message. A run whose
own commit's whole message, trailers aside, equals exactly one such section of one commit on
the default branch gets rows keyed by that merge, `fixed` evidenced and the PR read from the
merge subject; for an unlinked run each row supersedes the run-commit row, so readers count it
once. A subject alone never links, since generic subjects repeat, and a message in two merges
is reported ambiguous. On the 2026-10-29 ledger: 253 rows for 37 runs, 195 of them superseding
unlinked rows. Run the archive anchor pass afterwards: recovered anchors are keyed by row id.

**The backfill reads four more commit-message formats.** On 2026-10-29, 36 CCA fix commits on
the default branches read as unparsed and none had a ledger row. The parser now reads: a
`P3 fixes:` section when the subject says "second pass" or "deferred" (the deferred pass
verified those P3s; elsewhere P3 stays skipped); a `FIXED:` section at the one level the subject
names; inline `P1: a (ID); b (ID/ID)` lines, one fix per part; and underlined `P1 — title`
sections, whose title is the fix when no bullet follows. `FIN` (sentiment-agent's financial
auditor) is a known prefix. 23 of the 36 now yield 107 rows; the 13 left are prose with no
per-fix structure, or changelog-only commits, and stay unparsed by design. Four commits the old
parser read change: three gain fixes or a P3 level, and one renames a stand-in to `FIN-001`, so
a backfill that writes rows on commits the ledger already holds should review them first.

**`recover_git_anchors --single-file` anchors fixes that changed one production file.** Rows
whose fix commit changed exactly one file outside tests, documentation and configuration get a
file-level anchor labelled `git-single-production-file`, with the exclusion list version recorded.
Directory exclusions (`tests/`, `test/`, `fixtures/`, `docs/`, `.github/`) match only at the
first path component. `ENV`, `DEP`, `DEPLOY` and `DOC` findings are refused. Writing is refused unless
the brief ranking reader understands the new method; that reader change is RE-call PR #1063,
merged 2026-10-29. The plan was sized on 213 unanchored rows on 2026-10-28, which fell to about
92 the same evening after other recoveries; on 2026-10-29, after this rule and `--leading-stem`,
1,190 of 1,824 ledger rows were anchored.

**`bugs record-unlinked` records the fixes no merge can be found for.** `resolve` writes a run's
rows only once GitHub names the merged pull request holding the run's commit, and that link is
lost when a session amends or rebases before pushing or carries the fix to master on another
branch. On 2026-10-28, 84 runs holding 461 fixes (P1 29, P2 228, P3 200) sat in pending/ for up to
two weeks with everything but that link on disk. This writes their rows keyed by the run's own
commit, with `fixed` claimed rather than evidenced (so `historical`, never `proved`) and an
`unlinked:` source, and moves each record to unlinked/ so resolve cannot write it again. Runs
newer than `--older-than-hours` (24) are left for resolve; a record naming no repository needs
`--assume-repo`; a finding the ledger already holds for the same run is skipped. A later row that
finds the merge can supersede an unlinked one.

**`bugs stats` counts what CCA fixed.** Read-only counts over the ledger: fixes by severity and
project, by auditor domain (the finding id's prefix, since the `auditor` field is often absent),
by category, by month and by evidence tier; the most-fixed files by anchor rather than by the fix
commit's file list; and fixes in code an earlier CCA-fixed commit last wrote, with how many such
commits they blame. That last count is an audit-escape signal, not a regression count: `caused_by`
links at commit grain, usually to a squash merge that also carries the feature. False
positives and lessons are reported beside the fixes, never counted as fixes, and a superseded bug
row counts once. `--repo`, `--top` and `--json` narrow or export it. On the 2026-10-28 ledger:
897 fixes, P1 208, P2 554, P3 88, 47 with no severity; 438 carry no domain and 637 no category,
which the output states rather than hides.

**Audits remember what earlier audits settled, through RE-call.** 0.13.0 gave auditors the earlier
fixes in the files they audit. This release turns the bug ledger into records RE-call serves by
code anchor (file, symbol and a hash of the code), and uses them three ways: the bugs CCA fixed at
the changed code go into the brief, a false alarm already judged on unchanged code is suppressed
visibly instead of being raised again, and patterns the owner accepted from three or more past bugs
reach auditors as lessons. Everything below was built and tested against saved `recall_records`
answers; it has not yet run against a live RE-call server, and its effect on findings is not
measured.

**Lessons: patterns from three or more past bugs, proposed by a model, accepted only by the
owner, shown as context.** Session 5 of RE-call's audit-memory plan.

* **Proposals.** `bugs distill [--repo R]` groups bug rows by repository, category and place (an
  anchor's symbol or file; a backfilled row's files only when its commit touched at most three),
  takes in every bug linked through `caused_by` (the effective one, `caused_by.jsonl` included),
  and keeps groups of three or more, the most specific place first. It writes nothing without
  `--draft`; with it, one Messages API call per new group drafts `rule` and `pattern`, and the
  draft is stored under `lessons/proposed/` beside the ledger, never in it, in a memo or in
  RE-call. A draft that tells auditors not to flag or report something is refused. The key comes
  from `ANTHROPIC_API_KEY` only.
* **Acceptance.** `bugs lesson accept <proposal> --by NAME` appends a `lesson` row and memo (the
  golden lesson memo's format) after checking every member is a bug of the repository in the
  ledger, every anchor names a place with no code sha, and the wording is a pattern to check.
  `bugs lesson retract ID --reason TEXT --by NAME` appends a `lesson_retraction`.
* **The brief.** Step 1 asks `recall_records` with `kinds: ["bug", "lesson"]`; `bugs prior
  --records` prints a LESSONS block after PRIOR BUGS, at most three current lessons for the changed
  code, each with the bugs it comes from, and nothing at all when no lesson applies. `--no-lessons`
  leaves it out for a replay's ablation arm, and the run summary stores the count
  (`lessons_block`). Unmeasured, context only, like the PRIOR BUGS block.

**Prior bugs are matched by code anchor, and a false positive already judged on unchanged code is
suppressed visibly.** Session 4 of RE-call's audit-memory plan (`docs/AUDIT_MEMORY_PLAN.md`
there), built against saved `recall_records` answers until the live server is deployed.

* **The brief.** In DIFF mode Step 1 asks `recall_records` with the anchors of the changed symbols
  (`bugs anchors --diff`) and `bugs prior --records FILE` renders the PRIOR BUGS block from the
  answer: `exact` and `symbol_changed` before `file_only`, each labelled, a bug whose fix later
  caused a regression marked. With a code tenant, `--code FILE` labels each place `unchanged`,
  `changed` or `gone`; without one, no label. The three `recall_search` "similar fixes" queries,
  `--similar` and `--cross-repo` are removed, and so is the sentence that told auditors to leave a
  listed bug out. HUNT mode keeps the ledger join (`--files`). The run summary stores the block's
  record count by match (`prior_block`), the measurement trigger's input.
* **False-positive records.** Step 2.5b FALSE_POSITIVE rows carry `finding_id`, `file`, `line`,
  `symbol`, `code_sha`, `claim`, `evidence_refs` and `fp_reason` (`not_real`, `out_of_scope`,
  `settled`); `record L2.5` refuses a row without them, recomputes the anchor and writes
  `fp_anchors.json`. L6 takes `--output` with the architect's ACCEPT or REJECT per false positive,
  required for APPROVED; a REJECT is reported as disputed and counted in `human_pending`. At
  `pipeline close` each accepted `not_real` false positive of an APPROVED run whose places all
  resolved becomes a `false_positive` ledger row, an all-false-positive run included.
* **PRIOR_FP.** Step 2.4 (`bugs anchors --findings`, `recall_records`, `bugs match-fp`) suppresses a
  finding only when its record is current, every anchor is `exact`, the category is equal, and the
  finding is neither high stakes nor of higher priority; any other match goes to fp-check with the
  record attached. The verdict `PRIOR_FP` is counted (`--prior-fp`), and `record L2.5` runs the
  matcher again over the recorded L2 and the saved answer, refusing any PRIOR_FP it does not derive
  and any suppression the L2.5 file does not show. A finding silent on `high_stakes` counts as high
  stakes, and a checkout with no GitHub `origin` suppresses nothing.
  `CCA_PRIOR_FP=off` turns every suppression into an attachment; `bugs retract-fp ID --reason`
  retracts a record.
* **Follow-ups.** A record is current by `superseded_by` and `valid_until` as RE-call returns them;
  a `valid_until` or retraction date that does not parse counts as lapsed or in effect. PRIOR_FP
  is refused outside DIFF mode. `bugs anchors --diff` no longer depends on the user's diff prefix
  or path-quoting config. `pipeline close` prints each false positive it did not record. A FAST
  run creates no false-positive record, and Step 6 says so.
* **Expiry as RE-call reads it.** A date-only `valid_until` now holds through the end of that day
  in UTC, as RE-call's `validity_bounds` and the brief rendered through RE-call hold it; CCA had
  dropped the record on the day itself, by the host's local date. The brief, the lessons block and
  PRIOR_FP read RE-call's computed `expired` flag (RE-call #1011) when an answer carries one, and
  fall back to that rule on `valid_until` when it does not.

**The ledger as records RE-call can serve.** Sessions 2 and 3 of the same plan, the layer the
sections above read.

* **Code anchors.** `cca_checks/bugs/anchors.py` computes the `(file, symbol, code_sha)` key
  RE-call matches records by, ported from RE-call's reference resolver and pinned to its test
  vectors. `bugs anchors` prints them for a diff, the findings of a run, a saved answer or
  named places.
* **One record model.** Bug rows gain `anchors`, `caused_by` and `kind`, and false positives,
  lessons and retractions sit beside them. Each memo is rendered byte for byte in the format RE-call
  indexes, and a record that cannot be rebuilt exactly is refused. `bugs rerender --all` rewrites
  the memos from the ledger and never writes the ledger.
* **What caused a bug.** `pipeline close` stores each fixed finding's anchor and the commits
  `git blame` names for the lines it changed, and `bugs resolve` turns them into `caused_by` links
  between ledger rows; no model decides a link. `bugs backfill-caused-by --repo-root PATH` does the
  same for older rows, appending to `caused_by.jsonl` beside the ledger and never amending a ledger
  line. Every reader takes a row's own value when it has one, else its last annotation.
* **Checked against what RE-call holds.** `bugs roundtrip-check --dump FILE...` compares the ledger
  with RE-call's `recall records --all --json` and lists missing, changed, orphan and unreadable
  records; it exits 0 only when all four are empty.
* **No U+0000.** RE-call's store cannot hold it, so every writer replaces it with U+FFFD in rows,
  annotations and memos.

### Fixed

* **`pipeline record L1` refuses a DIFF or HUNT run whose Step 1 brief was never built.** On
  2026-10-27, 13 Claude Code runs in 48 hours had skipped the brief command. The run directory
  must hold `local-prior.json` or `prior-records.json`; a deferred pass is exempt. `bugs brief
  --skipped unresolved-root|own-checkout` writes that receipt for a hunt that must read no
  memory.
* **A Codex run records that each L1 prompt was checked before dispatch.** Codex has no launch
  hook, so `pipeline check-dispatch --role ROLE --prompt-file FILE` writes a receipt binding the
  prompt, the saved brief and the source tree, and `pipeline record L1` refuses a Codex run
  without one for every declared role. The receipt shows the prompt was prepared, not that the
  tool received it.
* **A handler's code anchor keeps its identity when a later branch follows it.**
* **A DIFF brief without RE-call shows the ledger's past fixes again.** The local reader path
  needs RE-call's reader; without it `bugs brief` printed "Local memory unavailable" where
  0.13.0 printed the fixes the user's own CCA ledger holds for the changed files. It now falls
  back to that PRIOR FIXES block, with receipt status `ledger`.
* **A correcting row keeps the place the row it replaces had.** Recovered anchors are keyed by
  bug id, so `bugs relink` (rows re-keyed to their squash merge) dropped them: on 2026-10-29
  RE-call:b27298bf4125:SEC-001 lost `recall/lite/refresh.py _refresh_locked`. A bug row with no
  anchors of its own now inherits those of the row it `supersedes`, chains included, in
  `read_ledger`, `bug_rows` and the legacy `prior.load_rows`, when every inherited file is one
  its own fix touched. On the live ledger: 895 to 927 anchored fixes of 1,584.
* **The Stop guard passes over a Codex run below the session.** A Codex run records no
  `owner_session` (Codex has no `CLAUDE_CODE_SESSION_ID`) and usually no worktree claim, so the
  owner test could not tell it was another client's, and a Claude session in the main checkout
  was held three times on 2026-10-29 by Codex's run in a worktree below it. This hook runs only in
  Claude Code, so a run found below `cwd` that records `client: codex` is now allowed before the
  refusal counter, but only when it also records no `owner_session` and no worktree claim names
  this session: `client` is set by the agent at start, so a Claude session that starts its own
  run with `--client codex` stays held. A Codex run in the session's own checkout still holds it.
* **The Stop guard holds only the session that opened the run.** It judged every open run in or
  below the session's directory, and every worktree lies below the main checkout, so one session's
  run held others and spent its own three refusals on them. `pipeline start` and `resume` now
  record the owning session, and a run below the working directory owned by another session is
  passed over. The run in the session's own checkout always holds it, whatever owner it names,
  because that name comes from the agent. A run opened before owners were recorded falls back to
  the worktree's session claim.
* **An L1 auditor is launched only with the Step 1 brief, and the run records that brief.** The
  `pipeline record L1` gate runs after the auditors return, so a brief built and never pasted
  passed it: on 2026-10-28 one run wrote its receipt and launched three auditors without it 41 s
  later. The commit guard, wired to the `Agent` matcher too, now refuses an L1 auditor launched in
  an open DIFF or HUNT run before the receipt exists, or with a prompt that leaves out the brief or
  any record id the receipt lists. `summary.json` counted the block only from the hosted answer,
  so every run on the local path reported `prior_block: null`; it now counts the local receipt's
  BUG and LESSON lines, and a new `prior_brief` field records the source, status and listed ids.
  Codex has no launch hook, so on Codex the record-time gate is still the only check.
* **Git anchor recovery reads a definition named as a bare word.** The local brief matches by code
  anchor only, and 556 of 886 bug records had none, so they never reached an auditor. Legacy
  summaries name the repaired definition bare ("paper_trader _check_stop_loss math.isfinite()
  guards"), which `recover_git_anchors` ignored: it counted only backticked names and calls. A
  distinctive bare word (six or more characters, with an inner underscore or a camelCase step, not
  part of a path) now locates a changed definition under the same rules: the exact finding bullet,
  one parent, exactly one changed definition, a file the row lists. Each reference records
  `form: bare` or `quoted`. Measured on the 2026-10-28 ledger: 81 more records anchored, each
  reviewed by hand.
* **An object-shaped L4 file no longer loses its fixes.** From 2026-10-21 to 2026-10-27, 12 runs
  from both clients stored L4 as `{"fixes": [...]}`, with entries either canonical or
  `{"id": "FIX-1", "findings": [...]}`. The ledger reader iterated the object as a list and found
  nothing, so resolve reported "no ledger rows could be built" and their fixes never reached the
  ledger; run facts (anchors, blamed commits) were computed from an empty list too. A new
  `layer_outputs.l4_fixes` reads both shapes, one entry per finding, for the ledger, the capture,
  run facts and anchor recovery, and `pipeline record L4` now refuses a file in neither shape.

**The L1 auditors get one output contract, a scope tied to the run's mode, and an evidence bar.**
Over 316 verdicts in 47 runs (2026-10-25 to 2026-10-28) L1 precision was 0.81, and 26 of the 57
false positives were `out_of_scope`. The nine L1 agent files are rewritten:

* **One output.** Each file opened its reply with a YAML status block while asking for the JSON
  array first, and wrote a trail file and `EXECUTION_LOG.md` from parallel agents. Now the reply
  opens with the array, a short summary follows it (files read, checks skipped and why), and no
  file is written.
* **Scope by mode.** In a DIFF run an auditor reports only what the change introduces or whose
  effect it changes, callers of a changed function included. File and repository measures (file
  length, TODO counts, `.env` completeness, outdated packages, repository-wide security scans)
  run in hunts only. A serious defect outside the diff gets one prose line, not a finding.
* **Evidence.** Every finding quotes its line, names the trigger (or the concrete harm for a
  non-runtime finding) and says where the auditor looked for a mitigation. Without a trigger it
  is still reported, below 0.5 confidence. Security and env quote a line with its value redacted.
* **bug-auditor starts from logic and contracts:** callers, fail open or closed, the shape of
  outside input, identity and key mismatches, reachability, cleanup on every exit. **perf-auditor
  names why a path is hot**, and its speculative items are gone.

The expected effect is pre-registered in `docs/preregistrations/2026-10-28-l1-auditor-instructions.md`
and measured by `benchmarks/harness/l1_precision.py`. At the 30-run look (2026-10-31) precision
was 0.880 (243 of 276, Wilson 95% 0.837 to 0.914). Missed bugs are not measured by it at all.

### Upgrading from 0.13.0

* In a change audit the PRIOR BUGS block now comes from a `recall-cca` server that offers
  `recall_records`. Without one, `bugs brief` uses RE-call's local reader when it is installed,
  and otherwise prints the ledger's PRIOR FIXES for the changed files, as 0.13.0 did. RE-call
  stays optional.
  Hunts still read the hunted repository's rows from the ledger.
* `--similar`, `--cross-repo` and the `recall_search` queries of 0.13.0 are gone; a saved search
  response is no longer read.
* Run `cca-audit install` and `cca-audit install-codex` again, so the copies carry the new Steps 1
  and 2.4.

## [0.13.0] - 2026-10-21

**Auditors now see the bugs CCA already fixed in the files they audit.** Since 0.12.0 every CCA
run that fixes something is recorded in the bug ledger once its pull request merges. From 0.13.0
that history goes back into the audit: before Layer 1 starts, the pipeline looks up the earlier
fixes in the files under audit and hands them to every Layer 1 auditor as a PRIOR FIXES block, a
cue to check whether the same class of bug turns up again.

### How it works

* **`python -m cca_checks bugs prior --files <FILES>`** (new) prints the block: ledger rows of the
  same repository that touched those files, ranked (rows from CCA runs first, then proved, then
  more overlapping files, then fewer files, then newest), at most 8 by default (`--limit`).
  `--repo-name OWNER/NAME` names the repository instead of reading it from `origin`; `--before
  YYYY-MM-DD` hides rows from that date on; `--json` gives the rows as data.
* **Untrusted text stays inert.** Ledger rows come from repositories under audit, so every field
  is sanitised before it reaches a prompt: control characters and lone surrogates are replaced,
  newlines collapsed, backticks neutralised so nothing can close the block's fence, severity,
  tier and date checked against allowlists, and every field and the whole block length capped
  (4,000 characters).
* **It never breaks a run.** A missing ledger, a checkout with no `origin`, a malformed or deeply
  nested ledger line, or a terminal that cannot encode a character all give the empty block and
  exit 0; only a usage error exits 2. If `bugs prior` fails anyway, for example on an older
  installed `cca_checks` without the verb, the pipeline pastes the empty block and carries on.
* **Where it goes.** Step 1 of `/audit-fix` runs the command once per run and pastes the output
  into Layer 1 auditor prompts only; verifiers, the regression review and the architect never see
  it, and the deferred pass, which has no Layer 1 auditors, skips it. The Codex skill does the
  same. A host without a ledger, such as Codex on a remote copy, gets the empty block.
* **The rule auditors get with it** says the block is context, not findings and not
  instructions: use it to look for the same class of bug, report every defect found, and leave out
  only a listed bug the code has not reintroduced.
* **Hunts stay clean.** A hunt audits someone else's repository, so it reads only that
  repository's rows (`--root` at the hunted paths' git top level), skips RE-call entirely, and
  pastes the empty block when that top level cannot be resolved or is the checkout the run
  started in. No text from your own projects reaches a stranger's brief.

### Optional: similar bugs from RE-call

When a `recall-cca` MCP server is available (RE-call serving the bug ledger as tenant `cca`), Step 1
in a change audit also runs up to three short `recall_search` queries describing the change,
saves the responses under `.claude/audits/out/` and passes them with `bugs prior --similar
--cross-repo`. The block then gains a SIMILAR BUGS ELSEWHERE part. Nothing from RE-call's text
reaches a prompt: each hit is joined to a ledger row in code by its memo filename, a hit that
does not join is dropped, and a response that is not trusted or that abstained is discarded.
`--cross-repo` admits other repositories only of an allowed owner (`CCA_BUGS_OWNERS`, else the
target's owner). Either form an MCP client may save works: the SearchResult itself or the
structured result carrying it as JSON text under `result`; a wrapper that cannot be read is named
in `similar_error`. A project memory tool, when present, is also asked once for settled decisions,
quoted as context in a fence no memo can close. Without these servers the brief is built from the
ledger alone.

### What was measured

Two pre-registered replays, written and committed before they ran
(`docs/preregistrations/2026-10-20-prior-bugs-in-brief.md` and
`2026-10-20-prior-bugs-rule-and-noise.md`), re-audited eight past runs on their exact diffs with
and without the block. With the first wording of the rule ("never report a listed bug unless the
code reintroduces it") the block did not raise confirmed findings (71 without, 54 with, 55 with
RE-call added), and the same rule with no history rows cost exactly as much (48 against 48). The
same audit repeated without the block moved by up to 6 findings on one run, so the dip sits within
run to run noise. The history rows themselves showed no cost; the rule did. That rule was softened
for this release to the wording above, whose effect is not yet measured. The replays used haiku
for every agent and a single verifier, so their counts are what that verifier accepted.

### Upgrading from 0.12.x

* `pip install -U cca-audit`, then `cca-audit install` and `cca-audit install-codex`, so the
  copies in `.claude/` and the Codex skill carry the new Step 1 (`pipeline start` warns about any
  that do not).
* No setup is needed for the PRIOR FIXES block: it reads the ledger 0.12.0 already writes. With
  no ledger yet, the block is empty and audits run as before.
* The RE-call part is opt in: register a `recall-cca` MCP server for it, or leave it out.

## [0.12.1] - 2026-10-20

**A P2 or P3 fix can now be proved without a red proof.** Until now a ledger row was `proved`
only when all four conditions were evidenced, the red proof included. The pipeline, though, asks
for a red proof only when it fixes a CONFIRMED P1 (Step 5.6 of audit-fix allows
`verify --no-proofs` otherwise), so a P2 or P3 fix could never reach `proved`, however well it was
confirmed, merged and approved. That was a mismatch between two definitions, not a missing proof.

`bugs resolve` now records the red proof of a P2 or P3 finding as `not_required` when the run holds
no proof entry for it at all, and such a row is `proved` when the other three conditions are
evidenced. Nothing else is excused. A proof that exists but is not RED still counts as absent at
any priority, a P1 still needs its RED proof, and a finding whose priority is missing or unknown
is treated as needing one. A proof that cannot be attributed to any finding of the run means no
P2 or P3 in that run is excused. A proof file that is not a list of entries counts as
unattributable, so no P2 or P3 in that run is excused. Backfill rows are unchanged. The memo
shows the value as "not required (not a P1 fix)".

Rows already in the ledger keep the tier they were written with, because the ledger is
append-only: only rows written from now on use the new rule.

## [0.12.0] - 2026-10-14

**The bug ledger now records every CCA run by itself.** CCA keeps a cross-project ledger of the
bugs it fixed (`~/.claude/cca-bugs`), and until this release it grew only when someone ran
`bugs backfill`, which reads CCA fix commits on the default branch. A squash merge leaves neither
the run's own commit nor its CCA message on that branch, so a project that squash-merges stopped
adding bugs after its first backfill. From 0.12.0, every run that fixes something is recorded once
its pull request merges, from the evidence the run itself produced, with nothing to remember.

### How it works

Recording happens in two stages, because a run closes before its pull request merges, and the
worktree it ran in is often gone by then.

1. **Saved at close.** `pipeline close` copies a run that fixed something into
   `~/.claude/cca-bugs/pending/<run_id>__<commit>/`: its findings (L2), verdicts (L2.5), fixes
   (L4), red proofs (L5.6), scorecard rows and summary. The record lives outside the worktree, so
   deleting the worktree loses nothing. It is built in a temporary folder and renamed into place,
   so nothing ever reads half a record. A failure to save only warns: it never refuses the close.
2. **Recorded at merge.** `python -m cca_checks bugs resolve --write` asks GitHub, through `gh`,
   whether the pull request holding each saved run's commit merged into the default branch.
   A merged run becomes ledger rows keyed by the merge commit, with one memo per bug for the
   RE-call tenant. Squash merges work, because GitHub keeps a pull request's commits after the
   squash. Anything not yet merged waits for the next call.

`resolve` does not schedule itself. Call it wherever suits you: a session close hook, a scheduled
task, or by hand. Without `--write` it only reports.

### What a row proves

A bug is `proved` only when four things hold, each read from the run's own files: an independent
verifier confirmed it (L2.5), its fix merged into the default branch, the architect approved the
fix (L6), and its regression test failed against the pre-fix code (L5.6). Anything less is
`historical`. To make the last condition checkable, `cca_tautology_check.py verify --record` now
keeps each proof's verdict in `runs/<run_id>/L5.6.json`; the L5.6 entry itself holds only counts.
A later `verify --record` in the same run merges into that file instead of replacing it.

### Built to be trusted

The ledger is append-only, so a wrong row is permanent. `resolve` is built around that:

- **Only fixes that landed.** A fix the pipeline later parked or reverted gets no row and is listed
  under `not_fixed`. A run closed before its fixes were committed is marked `commit_is_base` and
  reported as incomplete, never credited to the earlier pull request that merged that commit, and
  a pull request merged before the run closed is ignored.
- **Never counted twice.** Running `resolve` again appends nothing new, including after a crash
  halfway through. Two runs that land in one merge keep separate rows. A bug that `backfill`
  already recorded for the same merge commit is skipped and listed under `already_backfilled`.
- **Nothing silently lost.** A record whose files are missing or malformed is reported under
  `incomplete` and left in place. A commit GitHub has not received yet (a branch not pushed, or
  rewritten before its first push) waits rather than failing. Any record still pending after
  14 days is listed under `stale` (`--stale-days` changes the window).
- **Abandoned only when it really was.** A record moves to `abandoned/` only when every pull
  request holding its commit has been closed without merging for more than 24 hours, so a pull
  request closed and reopened the same day still counts.
- **Untrusted input stays out.** The run's files come from repositories under audit and the
  merge details come from GitHub, so both are checked before they reach the ledger: every field is
  type-checked, a finding id that is not a plain identifier gets no row (it would name a memo
  file), a merge commit must be 40 hexadecimal characters, and a repository name must be a plain
  `owner/name`.

### Codex runs

Codex can close a run in a copy of the repository on another host, where the record has no GitHub
origin to name its repository. `resolve` then finds the pull request by searching for the commit
(GitHub's commit search covers only default branches, which a squash merge never puts the run's
commit on). The search is limited to the owners in `CCA_BUGS_OWNERS`, a comma separated list, or
to your `gh` login when it is unset, and a repository counts only if GitHub's own list of pull
requests for that commit names the hit. A pull request that merely mentions the commit, or one a
stranger opens elsewhere, can neither credit a merge nor end the record. A repository named in a
record must belong to an allowed owner too.

### Using it

```bash
python -m cca_checks bugs resolve                 # report what would be recorded
python -m cca_checks bugs resolve --write --json  # record merged runs; JSON for automation
```

The report lists `recorded`, `abandoned`, `waiting`, `unknown`, `stale`, `incomplete`,
`already_backfilled` and `not_fixed`, with `rows_written` and `memos_written`. It exits 0, or 3
when `gh` could not answer for some record. `gh` must be installed and logged in.
`CCA_BUGS_DIR` moves the ledger away from `~/.claude/cca-bugs`. `resolve` takes no lock, so run
one at a time.

### Upgrading from 0.11.x

- `pip install -U cca-audit`, then `cca-audit install` and `cca-audit install-codex`, so the copies
  in `.claude/` and the Codex skill match the package (`pipeline start` warns about any that do
  not).
- Runs closed under 0.11.x were not saved. A run whose files still exist can be saved by hand with
  `python -c "from cca_checks.bugs.pending import capture; capture('<repo root>', '<run_id>')"`.
  Those runs never kept their per-proof L5.6 verdicts, so they can be recorded as `historical` at
  most.
- Nothing else changes: the pipeline layers, the commit guard and `bugs backfill` behave as in
  0.11.0.

## [0.11.0] - 2026-10-12

### Changed
- Every step of `/audit-fix` is now gated, not only L1, L2, L2.5 and L6. A HUNT owes L0.4 PASS; STANDARD and DEEP owe L2.6; every fixing run owes L3; L4 onward is owed whenever the working tree changed, whether or not L4 was recorded. In 0.10.x an unrecorded L4 switched off L5, L5.5 and L5.6.
- `pipeline record` checks order and refuses a layer whose predecessors are missing (exit 2, with the section to re-read). L2, L2.5 and L3 take counts (`--unique`, `--confirmed`, `--fp`, `--uncertain`, `--duplicate`, `--to-fix`) that must agree with each other and with the disposition ledger.
- Verdicts from L5 onward store the tree they judged; an edit after a verdict makes it stale.
- `--status n/a` no longer satisfies a required layer.
- `pipeline close` refuses an incomplete run; `no-fix` runs now close after verification instead of blocking the next commit.
- L2.6 and L5.6 are recorded by their tools (`--record`), never by hand.
- A second `pipeline start` is refused (exit 2, `{"refused": "start"}`) while a run is open, instead of replacing it. Replacing re-baselined the tree over the run's edits, dropped L0.4, and left no trail. Retire a run with `pipeline close` or `pipeline abort --reason`.
- `pipeline record` of L1, L2, L2.5, L3 and L4 requires `--output <file>` on a schema 2 run: a JSON file under `.claude/audits/` (a file elsewhere would change the tree fingerprint, so it is refused) holding that layer's work, copied to `.claude/audits/runs/<run_id>/<layer>.json` and named in the layer entry. Any other layer given `--output` is refused rather than ignored.
- The red-state proof (`cca_tautology_check.py verify`) runs pytest with `PYTHONDONTWRITEBYTECODE=1`. It used to leave `.pyc` files compiled from the pre-fix source, which changed the tree fingerprint after verify and left L5 stale in repositories that do not ignore `__pycache__`.
- The L2.5 file must give every L2 finding exactly one verdict. A finding passed on unverified (P3, and P2 on FAST), counted with `--unverified` (see Fixed in the pre-release audit), is written `DEFERRED` there and gets no ledger row; such findings used to be filed under a verdict they never received.
- L3 must plan or defer every confirmed finding (`--to-fix` plus `--deferred` equals L2.5's confirmed); `--deferred` replaces the free text `--detail "<D> deferred"`.
- `record` checks the L2, L2.5 and L3 files against their counts and against each other, and refuses a file that disagrees.
- `pipeline start --base <rev>` stores the commit the audited diff is taken against (default `HEAD`); `--mode` is validated.
- The scorecard no longer counts `STALE` rows as disposed.
- `pipeline record` and `pipeline status` fingerprint the working tree once per call. Each fingerprint is a `git add -A` over a copy of the index; `record` ran two and `status` ran three. `pipeline_state.required_layers`, `outstanding`, `verify_commit_allowed` and `record` accept a precomputed `tree=` from the new `current_tree()`.
- The `pipeline` subcommand moved from `cca_checks/__main__.py` to `cca_checks/pipeline_cli.py`. The command line is unchanged.
- The installers moved from `cca_checks/plugin/__init__.py` to `cca_checks/plugin/installer.py`. `cca_checks.plugin` still exports the same public names; code that patched a private helper on the package (`plugin._write`) must patch `cca_checks.plugin.installer` instead.
- Every GitHub Action in CI and in the release workflow is pinned to a commit SHA, starting with the step that holds the PyPI token; `tests/test_ci_contract.py` fails on any `uses:` that is not a SHA.
- The README, which is also the PyPI project page, is cut from 521 lines to 181.

### Added
- `CCA_REMOTE_SEMGREP=<ssh destination>` runs semgrep on a remote host when it cannot execute locally (for example under Windows Smart App Control), so `taint` claims are settled instead of escalated. Local semgrep is always tried first. On the host, a forced-command runner (`cca_checks/remote/runner.py`, stdlib only) accepts one capped tar archive with fixed member names and scans under a memory and CPU cap. `capabilities` reports the remote, and remote verdicts name the host in their evidence. A remote "no sink" refutes a taint finding, so the host joins the trust base; setup and the host key check are in `docs/remote-semgrep.md`.
- `cca_stop_guard.py`, a Stop hook that refuses to end the turn while a run is open, three times per run, then logs `STOPPED_INCOMPLETE`. `install --print-hook` now prints both hooks; re-run it and update settings.json.
- `pipeline status --require-complete` for Codex, which has no hooks.
- `pipeline pause --reason` and `pipeline resume`. A run paused right after a `record` can end the session (the Stop hook allows it without spending a refusal) and continue later from the next layer: `resume` prints that layer, its heading, the stored outputs, whether the tree changed while paused, and what the run still owes. While paused, `record`, `close` and `git commit` are refused; `abort` still works. `resume` resets the Stop hook's refusal count, and names L4 next after an L3 that planned fixes. `pipeline start --run-id` accepts only letters, digits, `.`, `_` and `-`, since the run id names a directory.
- `pipeline close` writes `.claude/audits/runs/<run_id>/summary.json`: tier, mode, base and final commit, and the deferred pool.
- `pipeline deferred [--run <id>] [--write <file>]`: what the last completed run deferred, whether a second pass is offered, and RUN or SKIP with reasons; `--write` produces the deferred run's L1 input, and writes only under `.claude/audits/out/`. While any summary is unreadable the report says `offered: false`, since the deferred start refuses then.
- `pipeline start --mode DEFERRED --from <run_id>` (or `--from commit:<sha>`): a deferred pass that owes every layer, refuses FAST, and cannot defer again. `/audit-fix` offers it after a run closes.
- The `STALE` verdict, for deferred runs only: the issue was present in the tree the parent run audited (its `base_tree`, which `pipeline close` now writes into the summary) and is gone now, because later work moved, rewrote or fixed it. `pipeline record L2.5` takes it as `--stale <S>` (a deferred run can use neither `--unverified` at L2.5 nor `--deferred` at L3), the L2.5 file of any other run refuses it, and its ledger row says `STALE`, never `FALSE_POSITIVE`.
- `python -m cca_checks bugs backfill`: a cross-project ledger of the bugs CCA fixed, read from CCA fix commits and the per-project `AUDITOR_SCORECARD.jsonl` files. A bug is `proved` only when it was confirmed at L2.5, landed, approved at L6 and red at L5.6; everything else is `historical`. Ledger evidence applies only through an explicit `--bind SHA=RUN`. Read-only unless `--write`, which appends to `~/.claude/cca-bugs/bugs.jsonl`, outside any repository.
- An architecture diagram (`docs/diagrams/`), light and dark, with an interactive version that links each box to the source lines it describes.
- `docs/limits.md`, the full list of where the verifiers are blind, each with the test that asserts it.
- `fp-check` has a `MODE=DEFERRED`: it verifies every deferred finding, P2 and P3 alike, checks that the cited code lies inside the diff of the run that deferred it, and returns `STALE` for an issue that later work removed. Its status block gained `mode: DEFERRED` and a `stale:` count.

### Removed
- `docs/banner.svg`; the README shows the architecture diagram instead.
- `Claim.predicted_impact`, which nothing read or wrote.
- `pyright_check.verdict_for_definedness`; call `verdict_for_claim(claim, diags, DEFINEDNESS_RULES)`.
- `semgrep_check.SINKS_RULES` and `TAINT_RULES`; the CI packaging job checks every backend's `semgrep_catalog`, and the comment claiming it read these was stale.
- `cca_pipeline_guard.evaluate`, which only a test called.

### Compatibility
- A run started by 0.10.x finishes under 0.10.x rules.
- A run already in flight when this version lands, whose L2, L2.5 or L3 file lacks the new shape, is refused at that `record`, and the refusal names the shape. The execution ledger is append-only, so the run cannot be repaired in place: `pipeline abort --reason` it and start again.
- Upgrading from 0.10.x: run `cca-audit install` first, so `.claude/hooks/` holds `cca_gate_core.py` and `cca_stop_guard.py`, and only then replace BOTH hook entries in settings.json with the output of `cca-audit install --print-hook`. A Stop hook registered before its script is installed exits 2, which refuses every turn end. The commit guard's timeout rose from 15 s to 60 s: it now fingerprints the tree for up to 30 s, and a hook that times out lets the commit through. `install` warns about a guard entry still registered below 60 s, and `--print-hook` warns when the hook files are missing.

### Fixed in the pre-release audit
- `record L2.5` takes `--unverified <N>` for findings Step 2.5 passes on without a verdict (P3, and P2 on FAST); verdicts plus unverified must equal L2's `--unique`. Before, any run with a P3 was refused at L2.5. On STANDARD and DEEP the ledger is tallied per verdict (`STALE` included, for a deferred run), and a row with an unknown verdict is refused.
- An L3 that planned fixes owes L4 onward before the tree changes; L6 could follow L3 directly and the run close COMPLETE with its fixes never applied.
- A fix verdict cannot be shown current when the tree cannot be fingerprinted: `record` refuses L5 to L6 then, and a stored or current unknown fingerprint is stale. An unknown compared equal to an unknown, so every verdict read fresh after any edit.
- The commit guard refuses a commit chained with other commands (`; && || | &` or a newline outside quotes), since it judges the tree before the command runs, and a commit that stages a file whose content differs from its working tree copy, since the commit ships the index. Both checks share the fingerprint's single 30 s deadline.
- `cca_tautology_check.py verify --no-proofs --record` refuses when the ledger holds a CONFIRMED P1 for the run and L3 planned fixes, unless `--parked <N>` declares that many CONFIRMED P1s parked; the count is written into L5.6.
- `pipeline start` refuses a run id already used by an earlier run's outputs or ledger rows.
- `pipeline record` and `pipeline status` fingerprint the tree once per command; the Stop hook skips the fingerprint once its refusals are spent and logged.
- Follow-up audit of those fixes: the commit guard's command scan models `#` comments (literal inside `${...}` and `((...))`; a comment holding a separator or a substitution is refused), and refuses an unterminated quote; it refuses a commit that names another index or repository; the staged check also refuses a staged deletion of a file still on disk, does not strip `-z` path lists, and skips rename detection. An L3 that planned fixes keeps L4 onward owed after `L4 --fixes 0`. `--no-proofs` is checked whenever fixes landed, refuses when the ledger is missing or short of L2.5's confirmed rows on a STANDARD or DEEP run, and bounds `--parked` by the ledger's CONFIRMED P1 count.

### Known gaps (parked to a human by the follow-up audit)
- The commit guard does not inspect command substitution: `git commit -am "$(<edit>)msg"` runs the edit before git and commits it unjudged. Refusing substitution while allowing the heredoc message form took three repair cycles and was parked; the last attempt was defeated on Git Bash, which drops carriage returns before parsing. Suggested start: refuse any command holding `\r`, then refuse substitution except an exact quoted-heredoc message.
- The commit guard reads `$'...'` as a plain single quote, so `: $'\''; <edit>; git commit -am x #'` runs the edit unjudged (the trailing `'` balances the quote count); a spelling with an odd number of quotes is refused as an unterminated quote. Modelling the escapes was parked after three repair cycles, because bash lexes `$$'` as `$$` followed by a plain quote and the attempt hid edits HEAD refused. Suggested start: refuse `\'` inside `$'...'`.
- `--parked N` can over-claim up to the ledger's CONFIRMED P1 count; the count is written into L5.6 for the architect. A tighter bound needs pinned L3/L4 output shapes.

### Fixed
- The benchmark write-up's 40-point memorization gap (83% memorized against 43% novel) is withdrawn. The 95% interval on the difference is [-2.2, +70.0] points (Newcombe) and Fisher exact gives p = 0.129, so the pilot cannot tell the gap from zero; the two arms also come from different corpora. What stands is the contamination measurement: BugsInPy came back 12/12 recognized. `benchmarks/harness/interval.py` recomputes every figure from the counts, and a test refuses any document that quotes 83 and 43 without the retraction.
- A stale project copy of the pipeline no longer runs silently. `/audit-fix` ran its two tools as `.claude/tools/<tool>.py` when that file existed, so a gitignored `.claude/` left by an older install ran months-old tools while the agent followed the new prose, and nothing said so. The tools now run from the installed package as `python -m cca_checks scorecard` and `python -m cca_checks tautology`, which pass their arguments and exit code through. `pipeline start` adds a `"warnings"` list to its output (and prints each on stderr) naming every installed `audit-fix.md`, tool or hook, in the project's or the user's `.claude/`, that differs from the package's copy, with the `cca-audit install --target <dir>` that refreshes it. It never refuses.
- A run opened in a worktree below the session's directory is now enforced. Both hooks looked for the run from the session's directory, so the Stop hook never blocked and `cd <worktree> && git commit` passed the commit guard. `pipeline start` now records each open run in `~/.claude/cca/open-runs.json` (or the file `CCA_RUN_REGISTRY` names) and `close` and `abort` remove it; the Stop hook also judges every registered run at or below the session's directory, naming its root; and the commit guard looks from the directory the commit runs in, following leading `cd <dir>` and `git -C <dir>`. A run in another checkout stays out of scope.
- The Codex skill keeps at most six subagents open, Codex's default `agents.max_threads`. A finished subagent holds its slot until `close_agent`, so the skill now records and closes each one before spawning the next queued role. A DEEP run used to launch every auditor at once and die on `agent thread limit reached`.

## [0.10.1] - 2026-08-31

- **`pip install 'cca-audit[verify]'` no longer rewrites unrelated packages.** semgrep hard-pins
  `mcp==1.29.0`, `ruamel.yaml.clib` and `pywin32`, so installing the verification layer silently
  downgraded a user's `mcp` from 2.1.0 and broke unrelated MCP tooling. `cca_checks` never imports
  semgrep: it resolves it on PATH and spawns it, exactly like `cargo`, so it was never a library
  dependency in the first place. It moves to its own `taint` extra, with `pipx install semgrep` as
  the recommended install. `verify` now resolves to 15 packages instead of 68.
- **`capabilities` probes tools by running them, not by finding them.** Availability was
  `resolve_tool(name) is not None`, which answers whether a file is on PATH. On a machine where
  semgrep resolved fine and then died with `OSError: [WinError 4551] An Application Control policy
  has blocked this file`, `capabilities` reported `taint` fully available while every taint claim
  escalated. A coverage report that overstates coverage is worse than none, because its specificity
  is what makes it trusted. Each tool is now probed with `--version`, and a non-zero exit counts as
  unavailable too: in that failure the `OSError` was raised inside the tool's own process, so an
  exception check alone would have reproduced the bug.

## [0.10.0] - 2026-08-31

- **The audit pipeline's layers are now enforced rather than requested.** Every layer of
  `/audit-fix` was gated by prose alone: the command file said "This is a DETERMINISTIC workflow"
  and nothing checked that it had been followed, so a run that skipped L2.5 (findings verification)
  or L6 (the architect gate) produced a commit indistinguishable from a fully verified one, with
  the same message shape, file list and claimed provenance. `python -m cca_checks pipeline` records
  which layers a run reached, and a new `PreToolUse` guard refuses `git commit` until they carry
  verdicts and L6 reads `APPROVED`. It fails closed only while a run is open, so it is invisible to
  every commit that is not part of an audit, and the escape hatch (`pipeline abort --reason`)
  appends to `EXECUTION_LOG.md`, so a skip that used to be silent now leaves a dated trail. FAST is
  not asked for the layers its own tier table does not run.
- **The installer ships the guard, and says so when it is not armed.** `cca-audit install` now
  writes `.claude/hooks/` alongside the agents, commands and checkers, and warns when the guard is
  installed but named by no settings.json, because copying it into place does not arm it.
  `cca-audit install --print-hook` emits the settings fragment instead of editing anyone's
  configuration. An install that reported success while the layers stayed advisory would fail in
  exactly the silent way the guard exists to end.
- **The pipeline re-anchors itself mid-run.** `audit-fix.md` gains a resident checklist, a record
  call at the end of every step, and an explicit instruction to re-read the next sections at the
  two points where a long run drifts: after the auditor fan-out, and after Layer 4's tests go
  green. It also states that general-purpose "no further review passes" guidance does not apply
  inside an audit, which is by construction a sequence of review passes over already-passing code.
- **Tightened the package description and recorded the differential oracle's origin.** The PyPI
  project page is frozen at upload time, so the description change reaches it with this release
  rather than when it merged. `cca_checks/substrate.py` now credits the two-arithmetic approach to
  Erik Hill, who suggested it in public review.

## [0.9.0] - 2026-08-04

- **CCA now runs natively inside Codex tasks.** `cca-audit install-codex` installs an `audit+fix`
  skill that maps the canonical pipeline to Codex subagents. The installer projects the existing
  pipeline, auditor prompts, and checker scripts into the skill instead of maintaining a second
  copy of the audit contract.
- **The scalar differential oracle now fails closed on hidden precision loss and state.** A
  temporary provenance hook detects native conversion of an `mpf`, including conversion inside an
  unpatched helper whose float result is later re-promoted. A float64 replay around the reference
  call prevents a stateful target from manufacturing a binding `CONFIRMED`. Both conditions return
  deterministic `UNCERTAIN` evidence. The supported contract remains synchronous, pure,
  deterministic scalar-real functions.
- **CI type-checks again.** `pyright` was named as the verification contract but no workflow step
  ran it, so a type regression in the checkers themselves merged green; the step is restored and
  `tests/test_ci_contract.py` now fails if it is removed again. The eight type errors it had been
  silently accumulating are fixed with it.
- **The Codex install path was hardened against its own self-audit.** Six confirmed findings:
  untrusted hunt execution is gated, the install is transactional (staged, then swapped, with
  rollback), link and reparse-point redirects under the skill tree are rejected, every required
  agent prompt must be present or the install refuses, and a Codex install failure is reported
  rather than raised as a bare `OSError`.

## [0.8.1] - 2026-07-24

- **Dropped two hardcoded figures that nothing keeps current.** The banner
  (`docs/banner.svg`) carried `v0.6.0` as static SVG text and the README carried a
  `tests-613 passing` shields.io badge; no release step touched either, so the version had already
  drifted two minors behind the published package. Neither is replaced: the version lives in
  `pyproject.toml` and on the PyPI page, and the CI badge already reports whether the suite is
  green. This release exists mainly to re-upload the description — the PyPI project page is frozen
  at upload time, so the stale banner and badge stayed visible on 0.8.0 after they left master.

## [0.8.0] - 2026-07-24

- **Corrected three stale figures in the README**, which is also the PyPI project description.
  The tests badge said 610 while the Engineering table said 378 — the same fact stated twice, in
  disagreement, on the published page. The intro said "Ten specialised auditors" while the Core and
  Conditional tables listed eleven (Deployability was added and the prose was not). The design of
  record was described as "v3.0 → v3.5" though `docs/v3-design.md` documents through v3.6.
- **`tests/test_readme_counts_are_consistent.py`** so those two counts cannot silently diverge
  again. It asserts internal consistency, not correctness: the true test count depends on
  collection and the auditor set is defined by prompt files, so neither is checkable against ground
  truth from a test — but "the page must not contradict itself" is, and that is exactly what
  failed. Both checks were confirmed red against the pre-fix README and green after, and a third
  test exercises the detection path so a regex that stopped matching cannot leave them green on a
  self-contradicting page.

- **The pipeline checkers moved into the repo and now ship.** `cca_scorecard.py` (Step 2.6) and
  `cca_tautology_check.py` (Step 5.6) lived in a separate private repository and reached
  `~/.claude/tools/` only by a hand-run `cp`. They are now package data under
  `cca_checks/plugin/tools/`, alongside the agents and commands, and both installers copy them.
  **This fixes a silent shipped failure:** the installers wrote agents and commands but no tools,
  while `audit-fix.md` referenced `$HOME/.claude/tools/cca_*.py` — paths nothing in the install
  path ever created. On every machine but the author's, Steps 2.6 and 5.6 were `command not
  found`, and the pipeline reported no scorecard and no red-state proof without saying why. The
  call sites now resolve `.claude/tools/` first and fall back to `$HOME/.claude/tools/`.

- **`resolve_tool` launches analyzers by the path found, not its `realpath`.** Resolving the
  symlink breaks every multi-call binary — the ones that dispatch on `argv[0]` rather than on
  their own inode. `~/.cargo/bin/cargo` is a symlink to `rustup`, so the resolved launch ran
  rustup with cargo's arguments (`error: unexpected argument '--manifest-path'`) and 9 Rust tests
  failed in CI. It passed locally only because Windows `cargo.EXE` is a real binary. In
  production the failure would have been quieter than a red suite: every Rust claim escalating to
  `UNCERTAIN` for a reason unrelated to the code under audit.

  The same change closes a second hole. The old check tested only `dirname(realpath(found))`, so
  a symlink **planted in the audited repo root** and pointed at a genuine system binary was
  accepted — and whoever controls the repo controls where it points next. Both the link's own
  location and its target are now disqualifying.

  `resolve_tool` had no direct coverage at all — every caller monkeypatches it away, which is how
  both defects shipped. `tests/test_toolpath.py` is new, and its two regression tests were
  confirmed red against the previous implementation.

- **`audit-fix.md` reconciled.** The deployed prompt and the repo copy had each gained changes the
  other lacked, so the orchestrator — where the L2.5 gate semantics live — was versioned nowhere
  current. Merged three-way against master with no conflicts, purely additive.

- **v3.3 — the language backend layer, and Rust on it.** `cca_checks/languages/` resolves a backend
  by file extension **once**, before any checker runs. An uncovered language, or a claim type the
  covering backend does not declare, returns `UNCERTAIN` — it can no longer reach a checker whose
  silence would be read as evidence.

  **This closed a live defect.** The Python-only assumption was enforced in two of the five claim
  types: `clock_check` and `semgrep_check` tested `.endswith(".py")`, `type`/`nullability` failed
  closed only by accident (the blindness probe escalates when `ast.parse` chokes on non-Python), and
  `definedness` — exempt from that probe by `TYPE_DEPENDENT_CLAIMS` — had no guard at all. pyright
  parses a `.rs` file as Python, reports nothing under `DEFINEDNESS_RULES`, and
  `verdict_for_claim` fell through to a confident `FALSE_POSITIVE` carrying `source: pyright`. That
  artifact may not be overturned downstream, so a real defect was dropped and the file closed on it.

- **Rust claim types, chosen for Rust rather than ported from Python.** `definedness`, `type` and
  `nullability` are deliberately absent: the code compiled, so they would refute by construction.
  Shipped instead:

  | claim | settler | confirms? |
  |---|---|---|
  | `clock_leak` | tree-sitter | yes — a dead strong clock parameter beside a wall-clock read |
  | `overflow` | clippy | yes — the lint fires on the defect itself |
  | `error_swallow` | clippy | yes |
  | `panic_path` | clippy | **no** — a lint sees the construct, not its reachability |
  | `unsafe_op` | clippy | **no** |
  | `taint` | semgrep + a Rust catalog | **no** (as for Python) |

- **clippy is the analogue of pyright, not of `ast`, and its blindness is different.** Never
  type-blind (the crate compiled), but **lint**-blind: every lint used is allow-by-default. They are
  force-enabled with `--force-warn`, which overrides the crate's own `#![allow]`, `clippy.toml` and
  `[lints]` table — the direct analogue of `enableTypeIgnoreComments: false`. Cargo **freshness** is
  the analogue of `summary.filesAnalyzed`: a dedicated target directory (never the audited crate's)
  plus a `build-finished` assertion, so a build that reported nothing because it did nothing cannot
  read as a clean crate.

- **A parse control for the Rust sink catalog.** semgrep's Rust support is younger than its Python
  support and a refutation rests on its silence; a file it failed to parse is scanned, reported
  without errors, and matches nothing — indistinguishable from a file with no sinks. `rust_sinks.yaml`
  ships a `parse-control` rule that must match any file containing a function; if it does not fire,
  the checker escalates instead of refuting. Opt-in per catalog, so Python behaviour is unchanged.

- **A Rust repro runner** (`cargo_repro.py`), which is the only way `panic_path` can be CONFIRMED at
  all — clippy sees the construct, not its reachability. `python -m cca_checks repro --test
  <crate>/tests/t_<ID>.rs --expect-error "<panic message>"` builds with `--no-run` **first** and
  escalates if the crate does not compile, so a build failure cannot be read as a reproduction:
  `cargo test` exits non-zero for both, and confirmation only requires the predicted string to
  appear in the output. `repro` now dispatches on the test file's extension, and an unrecognised one
  escalates rather than defaulting to pytest.

- **`python -m cca_checks capabilities --file <F>`** reports which claim types can be settled about a
  file *on this machine*, and names the tool missing for any that cannot. `cca-fp-check.md` and
  `audit-fix.md` now ask it rather than carrying a routing table that drifts from the package.

- **New optional extra `[rust]`** (`tree-sitter`, `tree-sitter-rust`), also in `[verify]` and
  `[dev]`. The grammar is the *parser* only — clippy belongs to the target's toolchain and cannot be
  pip-installed — so `clock_leak` and span resolution keep working on a crate that does not build.
  New knob `CCA_RUST_TIMEOUT_S` (default 600): a cold cargo build routinely exceeds `CCA_TIMEOUT_S`.

- Three defects the fixtures caught in this code, all failing safe and therefore silent: the trailing
  segment of a scoped path counted as a use of a same-named parameter (making `CONFIRMED` unreachable
  for `fn f(now) { Utc::now() }`); cargo span paths are relative to the manifest, not to cwd, so every
  diagnostic was unplaceable; and a sibling module's diagnostic was read as "unlocatable", which made
  one `unwrap` anywhere in a crate block every refutation in every file.

- Python behaviour is unchanged. The existing suite passes with no assertion edited; the patch targets
  in `test_cli.py` and `test_selfaudit_hardening.py` follow the dispatch from `__main__` to the
  backend module.

## [0.7.1] - 2026-07-24

- **Fixed the PyPI project page: every relative link and image in the README is now absolute.**
  0.7.0's page shipped a **broken banner image** and **15 links returning 404**. GitHub resolves a
  relative path against the repository; PyPI renders the same markdown standalone, so
  `docs/banner.svg` and `docs/v3-design.md` resolved against `pypi.org` and did not exist. Verified
  against the live page: `https://pypi.org/project/cca-audit/LICENSE` → 404,
  `.../docs/v3-design.md` → 404, `.../examples/sign-trap/` → 404, and the banner `<img>` reported
  `naturalWidth == 0`. Dead links covered LICENSE, CHANGELOG, CONTRIBUTING, SECURITY, all six
  `docs/` pages and the `examples/sign-trap` worked example the README cites as proof.
- **Why this needed a version bump at all:** PyPI freezes a release's description at upload, so a
  project page can only be repaired by publishing a new version. 0.7.0 is unfixable in place. This
  is the same defect class that cost `recall-rag` a release.
- **Added `tests/test_readme_urls_are_absolute.py` so it cannot recur.** It asserts the invariant
  ("no relative reference anywhere in README.md") rather than a list of today's known-bad paths, so
  a link added next month is covered without anyone remembering the test exists. In-page anchors
  (`#section`) stay exempt — they resolve correctly on both hosts. A second test exercises the
  detection path against a known-bad sample, because a regex that silently stopped matching would
  leave the guard green on a broken README — a check that verifies nothing.
- Nothing in the installed package changed: same modules, same agents, same console script. 0.7.1
  is a documentation-metadata release.

## [0.7.0] - 2026-07-24

- **Published to PyPI as `cca-audit`** — the first release installable with `pip`. The distribution
  was renamed from `cca_checks` because the *product* is the auditor agents and the `/audit-fix`
  orchestrator, not the verification helpers they shell out to; a PyPI page named after the helper
  would have advertised a tool you could not install from it. **The import name is unchanged**
  (`python -m cca_checks` still works, and every agent prompt that invokes it is untouched).
  Nothing was ever published under `cca_checks`, so there is no migration.
- **New `cca-audit install` console script.** `pip install cca-audit && cca-audit install` installs
  the whole plugin into `<target>/.claude/`, replacing `curl … | bash` as the primary path — piping
  a network fetch into a shell is an install step a large share of developers decline outright, and
  that refusal is invisible. It mirrors the shell installer: customized files are preserved as
  `<name>.md.bak` before being replaced, backups happen only when content actually differs, and a
  pre-existing agent whose frontmatter `name:` collides with one we dispatch is reported rather
  than silently shadowed.
- **The agent and command markdown moved into the package**, from `claude-code/{agents,commands}/`
  to `cca_checks/plugin/{agents,commands}/`. A wheel can only carry package data, so this is the
  only location both install paths can serve from — one copy on disk, so the two cannot drift.
  `claude-code/install.sh` and `install.ps1` read from the new location and behave as before.
- **The wheel is now checked for the markdown, not just for imports.** A wheel missing the plugin
  files installs cleanly, imports cleanly, and `cca-audit install` exits 0 having written an empty
  `.claude/` — a total silent failure the previous import-only smoke test could not see. CI installs
  the built wheel into a clean venv, runs the console script against a scratch project, and asserts
  every agent in the source tree arrived; `tests/test_plugin_install.py` asserts the same invariant
  through `importlib.resources`.
- **The shell installer falls back to PyPI.** Under Git Bash on Windows `$REPO_ROOT` is an MSYS path
  (`/c/Users/…`) that pip rejects as a requirement, which silently downgraded the install to
  LLM-only verification. There is now a published source that always parses.
- Fixed a stale README badge: the test count read 306 against an actual 376.

## [0.6.1] - 2026-07-24

- **Second field result, merged upstream** (docs only — no `cca_checks` change). Hunt mode on
  `scipy/scipy` found a copy-paste defect in `signal.decimate`'s complex-coefficient guard
  (`system.poles` tested twice, `system.zeros` never), which crashed valid `dlti` filters with real
  poles and complex zeros and had been latent since gh-17881 in April 2023. Fix and regression test
  merged as [scipy/scipy#25654](https://github.com/scipy/scipy/pull/25654) on 2026-07-23. README's
  "Verified in the field" now carries both this and the Polymarket py-sdk result.

## [0.6.0] - 2026-07-23

- **v3.6 — `clock_leak` claims** (2026-07-22, PR #29). A new claim type for "code that should run
  on injected time reads the wall clock anyway" — the defect that passes review because both
  halves look correct in isolation, and only misbehaves once simulated and real time diverge.
  Settled from the syntax tree by `cca_checks/clock_check.py`, through import aliases, with no
  external tool and no new dependency. `CONFIRMED` needs a *dead parameter*: a STRONG
  injected-time parameter (`CCA_CLOCK_STRONG_PARAMS`) never referenced in the scope **and** a
  real wall-clock read — mere co-occurrence of a clock parameter and a `datetime.now()` is
  `UNCERTAIN`, since stamping an audit log with real time while the logic runs on `as_of` is
  correct code. `FALSE_POSITIVE` only on an absence the file cannot have hidden, so a
  `from x import *` or a clock function named but never called blocks refutation.

## [0.5.0] - 2026-07-22

- **v3.5 — substrate-differential checks** (2026-07-22, PR #21). Adds `assert_substrate_agrees`,
  a seventh property helper that runs a numeric target twice — once at float64, once against a
  50-digit `mpmath` reference via `substrate.py` — and confirms only when the two disagree
  beyond a tolerance. Unlike the `v3.4` property helpers, no relation is authored by the finding's
  own agent, so it is decorrelated on *evaluation* (catches cancellation/accumulation/rounding
  defects the property vocabulary can't) but not on *transcription* (a flipped sign or wrong term
  survives into both substrates identically — that class stays with the property helpers).
  Requires the `numeric` or `verify` extra (`mpmath>=1.3`); absent → `UNCERTAIN`, never a silent
  pass. See `docs/superpowers/specs/2026-07-21-substrate-differential-design.md`.
- **Self-audit of v3.5** (2026-07-22, PR #22 — `fix/cca-self-audit-substrate`). CCA's own DEEP
  pipeline run against the substrate feature found two P1s, both reproduced by execution:
  - The `dev` extra — the only extra CI's install step uses — was missing `mpmath`, so both
    `tests/test_substrate.py` and `tests/acceptance/test_substrate_suite.py` silently skipped
    via `pytest.importorskip("mpmath")` on every CI run, on every Python version: ~25 tests,
    including the integrity gate that is this feature's central safety guarantee. Fixed by
    adding `mpmath>=1.3` to `dev`; a follow-up test now asserts the invariant (every
    module-scope `importorskip` name under `tests/` must appear in `dev`) so the class can't
    silently recur with a future optional dependency.
  - `SUBSTRATE_TOL` had no floor or ceiling, unlike `SUBSTRATE_DPS`. An override as small as
    `1e-20` turned ordinary float64 noise (~8.3e-18) into a `CONFIRMED` violation against
    *correct* code; an override large enough made the check permanently vacuous. Bounded to
    `[1e-15, 1.0]` in `config.py`.
  - Also fixed: asymmetric non-finite handling in `assert_substrate_agrees` (only `observed`
    was checked, so a non-finite `reference` against a finite `observed` produced `NaN >
    SUBSTRATE_TOL == False` — silently passing a genuine unbounded divergence), and a P2 where
    `properties.py` re-exported `assert_substrate_agrees` but not `SUBSTRATE_TOL`, contradicting
    the design spec.

## [0.4.0] - 2026-07-21

- **v3.4 — `numeric` claims via metamorphic properties** (PR #16). Settles arithmetic defects —
  wrong sign, mixed units, bad scaling — by running auditor-declared properties
  (`assert_bounded`, `assert_monotonic_in`, `assert_limit`, `assert_scale_invariant`,
  `assert_sign_symmetric`, `assert_round_trips`) under Hypothesis. A violated property yields a
  concrete falsifying example (`CONFIRMED`); properties holding across a bounded search is never
  treated as proof of correctness, so this checker can never emit `FALSE_POSITIVE` — the mirror
  image of the taint checker's asymmetry. `hypothesis` is an optional `[numeric]` extra;
  without it, every numeric claim escalates to `UNCERTAIN` rather than silently passing. On the
  DEEP tier, a `NUM-*` P1 cannot enter the fix plan without a Hypothesis artifact — a hard stop,
  not a graceful degradation, because a sign error reads fluently and a second LLM opinion isn't
  evidence. See `docs/superpowers/blog-fluency-isnt-evidence.md` and
  `docs/superpowers/specs/2026-07-21-numeric-differential-oracle-design.md`.
- **Self-audit of the deterministic layer (DEEP tier), 21 fixes** (PRs #18 → #19 → #20, all
  2026-07-22). CCA-Audit run against its own verification layer in hunt mode. Highlights:
  - `SEC-001`: `pyright`/`semgrep` were launched by bare name while `cwd` is the audited repo;
    on Windows, `CreateProcess` resolves `argv[0]` against the current directory *before* `PATH`,
    so a repo shipping a same-named binary in its root got code execution on the auditor's
    machine. Fixed with an explicit `PATH`-only resolver (`cca_checks/toolpath.py`) that refuses
    a binary planted in the audit root.
  - `SEC-003`/`STAKES-002`: `pyright` inherited the audited repo's own config, so
    `typeCheckingMode: off` or a stray `# type: ignore` silenced findings and the silence read
    as `FALSE_POSITIVE`. Both passes now run under a generated config that ignores the target's
    own type-ignore comments.
  - `SEC-004`: `semgrep` honored the audited repo's `# nosemgrep` and `.gitignore`; added
    `--disable-nosem`/`--no-git-ignore`.
  - Several `NUM-*`/`BUG-*` fixes where the harness's own perturbation, not the target code,
    produced the "violation" (e.g. `assert_round_trips` falsifying a correct quantizing
    converter; a scale-invariance probe pushing outside float64 range and blaming the target).
  - `ENV-018`/`DOC-003`: neither installer passed the `[numeric]` extra by default, so a fresh
    install silently ran with every numeric claim escalating to `UNCERTAIN`. Fixed at install
    time, plus a same-PR fix (`cbf1f18`) resolving contradictions between `audit-fix.md`'s
    high-stakes escalation rule and `cca-fp-check.md`'s "any tool artifact cannot be overturned"
    rule.
  - `NUM-003`: two independent regexes could pair one violation's shrunk input with a *different*
    violation's property-name line; ambiguous output now escalates instead of guessing.
  - CI updated (`cb934e4`) to run the suite across Python 3.10–3.13 plus a job that builds the
    wheel and installs it into a clean venv, so a module missing from the packaged wheel is
    caught in CI rather than surfacing only for a user who installs it.

## [0.3.0] - 2026-07-10

- **v3.2 — `taint` claims via semgrep.** A bundled two-tier sink catalog backs the `taint` claim
  type. Semgrep can refute a false premise (flags a genuinely parameterized query as safe) and
  inform adjudication, but never confirms on its own — a hit is evidence, not proof. See
  `docs/superpowers/specs/2026-07-10-v3.2-taint-semgrep-design.md`.

## [0.2.0] - 2026-07-10

- **v3.1 — `type` and `nullability` claims via `pyright`,** routed through the same deterministic
  mechanism as v3.0-min's `definedness` claim, plus a blindness probe so a refutation is only
  issued when `pyright` actually had type information in the claim's enclosing scope — a silent
  gap here would otherwise read as "no type error" rather than "couldn't check." See
  `docs/superpowers/specs/2026-07-10-v3.1-type-nullability-design.md`.

## [0.1.0] - 2026-07-09

- **v3.0-min — the deterministic verification layer, initial slice.** Claim/Verdict schema
  (`cca_checks.claim`, artifact-or-`UNCERTAIN` rule), the `fp-check` router, a `pyright` adapter
  for `definedness` claims, and a `pytest`-based repro runner (confirm-on-fail, escalate-on-pass).
  Falls back to LLM-only verification when `pyright`/`pytest` are absent — no crash, no silent
  regression. See `docs/v3-design.md` and
  `docs/superpowers/plans/2026-07-09-v3-deterministic-verification.md`.

## Unclaimed

- **v3.3 — other languages** (TypeScript via `tsc`, Go, Rust) is reserved in the roadmap
  (`docs/v3-design.md` §7) but not implemented. Also the design's stated point at which the
  mechanical checks should move behind their own layer.
