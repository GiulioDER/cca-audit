# CCA in opencode

[opencode](https://opencode.ai) gets two commands:

- `/audit-fix` is the full pipeline, the same `audit-fix.md` Claude Code runs, with the same
  auditor, verifier, reviewer and architect agents dispatched as opencode subagents, and a plugin
  that runs Claude Code's guards.
- `/cca-lite` is one agent with no subagents, sized for a small local model: only the
  tools confirm its findings, and nothing reviews its work.

Both record every step with `python -m cca_checks pipeline`, and a step the gate refuses is not
done. Both work with any model opencode can reach, OpenRouter's included.

## Install

```bash
pip install 'cca-audit[verify]'   # in the Python that opencode's shell runs
cca-audit install-opencode         # into ~/.config/opencode/
cca-audit install-opencode --target .opencode   # or for one project only
```

Restart opencode afterwards: it loads plugins at start. The installer writes, below the config
directory (`<config>`):

| Path | What it is |
|---|---|
| `<config>/commands/audit-fix.md`, `<config>/commands/cca-lite.md` | the two commands |
| `<config>/agents/cca-<role>.md` | the thirteen Claude Code agents as opencode subagents, plus `cca-fixer` (one fix each) and the hidden `cca-orchestrator` that `/audit-fix` runs as |
| `<config>/plugins/cca-gate.ts` | the gate plugin |
| `<config>/cca-audit/pipeline.md` | the canonical pipeline, which `/audit-fix` reads |
| `<config>/cca-audit/hooks/` | Claude Code's guards (the commit guard is `cca_pipeline_guard.py` and its `cca_guard_*.py` parts), and `cca_opencode_gate.py`, which hands them what opencode does |

A differing file already there is kept as `<name>.bak`. The plugin runs the guards with the
Python that ran the installer; install again after moving cca-audit to another Python.

## `/audit-fix`

```
/audit-fix                  # the uncommitted changes, tier chosen by the pipeline
/audit-fix fast
/audit-fix no-fix
/audit-fix files src/app.py
/audit-fix hunt src/payments
```

The arguments, tiers, layers and report are those of Claude Code's `/audit-fix`. What differs:

| Claude Code | opencode |
|---|---|
| an Agent call | the `subagent` tool with `agent: cca-<role>`; each call runs in its own child session, and the calls of one step are issued together |
| the commit guard (PreToolUse on Bash and PowerShell) | the plugin, before every shell call. opencode's shell is PowerShell on Windows and the plugin learns which only after the call, so each command is read both ways and refused if either reading finds a refused commit |
| the L1 brief check (PreToolUse on Agent) | the plugin, before every `subagent` call |
| the fixer rule (PreToolUse on Edit, Write, MultiEdit and NotebookEdit) | the plugin, before every `edit`, `write` and `patch` call, with the calling agent's name: only `cca-fixer` edits the code under the run, and every file a patch names is judged |
| the Stop hook | the plugin, when a root session ends its turn: the stop guard's reason is sent back into the session as a message, three times at most, as Claude Code's block is. Subagent sessions are never held |
| the Skill check | none: opencode passes a command's arguments as typed |
| `pipeline start` | `pipeline start --client opencode`, so a Claude Code session above it is not held by this run, nor an opencode session by a Claude Code run below it |

The role agents keep their prompts and lose every tool their Claude Code version lacks: no edit
(but for `cca-fixer`), no Code Mode (`execute`), no nested subagents, no web. Neither client's
guard reads what a shell command writes: an orchestrator that edits the code through the shell is
not refused, in opencode as in Claude Code. `cca-orchestrator` denies Code Mode too:
with it, a model in the 2026-12-13 spike dispatched no agent at all.

### Choosing models

Each agent runs on the model opencode gives it: the session's, unless your `opencode.jsonc`
names one by agent id. Running the verifier and the architect on another model family than the
auditors makes their check more independent:

```jsonc
{
  "model": "openrouter/openai/gpt-5.1-codex-mini",
  "agents": {
    "cca-fp-check": { "model": "openrouter/deepseek/deepseek-chat-v3.1" },
    "cca-architect-reviewer": { "model": "openrouter/anthropic/claude-sonnet-5.5" }
  }
}
```

The gate holds whatever the model; a weak model gets refusals, not unverified commits. It cannot
make an auditor find what it misses.

## `/cca-lite`

```
/cca-lite                  # the uncommitted changes
/cca-lite no-fix           # report only
/cca-lite files src/app.py
/cca-lite commit 2
```

The command asks for a narrower scope past 400 changed lines or 8 files.

### What the LITE tier enforces

| Layer | On LITE |
|---|---|
| L1, L2 | the agent's findings, recorded with the schema `/audit-fix` uses; `record L2` refuses a `path-containment` finding, which needs STANDARD or DEEP |
| L2.5 | each CONFIRMED row names the `check` claim or `repro` test that confirmed it in `settled_by`; `record L2.5` runs that tool again and refuses a row it does not confirm again, or that names none. FALSE_POSITIVE and DUPLICATE are refused. A finding no tool confirmed is UNCERTAIN (P1) or DEFERRED (P2, P3) |
| L2.6, L5.5 | not owed: there is no auditor ledger and no regression reviewer |
| L3 | only CONFIRMED findings are planned |
| L4, L5 | the fixes and their tests; `record L4` refuses a fix whose finding L2.5 did not confirm, and a file that leaves out a planned finding without declaring it `parked` with a reason |
| L5.4 | the deterministic fix audit (`fixaudit check` and `record`), as on FAST |
| L5.6 | owed whenever the run fixes; `tautology verify --record` refuses until every planned finding, P2 included, has a RED proof or is declared parked |
| L6 | not owed: no architect. L2.5 takes no FALSE_POSITIVE, so there is none for an architect to accept |

If a tool ran on a finding it did not confirm, the command asks the agent to keep its words in
`tool_said`; the gate does not check that.

A LITE run starts in DIFF mode only and takes no `--auditor`. Record L2.5 from the repository
root: the checkers resolve the findings' files against the working directory.

### What it does not give you

- No independent second look. A finding no tool confirmed stays unverified and is not fixed; the
  report lists it as a lead.
- No dismissal by a tool, so a lead that is wrong stays in the report. A P1 waits for a person; a
  P2 or P3 joins the pool `/audit-fix deferred` can take. That pass judges only code inside the diff
  against the run's base commit: a finding in unchanged code, which `files` can raise, it drops as
  out of scope.
- No promise that a CONFIRMED P1 or P2 is fixed. One the agent could not fix is declared parked: the
  report lists it with its reason, and it joins the same pool, where that scope check is skipped.
- No proof that a CONFIRMED is the defect described. It says that the named check reported a problem
  of its kind at that line, or for `clock_leak` in the function around it, or that the named test
  failed; nothing checks that this is the problem the finding describes.
- The repro tests live under `.claude/audits/repro/`, which the tree fingerprint ignores, so a
  `no-fix` run leaves the project untouched.

The gate plugin holds a LITE run as it holds any other: no commit while it owes a layer, and the
turn does not end quietly with the run open.
