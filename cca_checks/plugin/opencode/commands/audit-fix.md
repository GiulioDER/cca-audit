---
description: "CCA audit+fix: tiered, gated pipeline with parallel auditor subagents. Args: (empty)|commit N|files ...|hunt <paths>|no-fix|p1-only|no-pr|fast|deep|deferred|continue|bugs"
agent: cca-orchestrator
subagent: false
---
# CCA Audit + Fix (opencode)

Arguments: `$ARGUMENTS`

Before any repository action, read `<cca-home>/pipeline.md` completely with the read tool. It
is the canonical pipeline, the same file Claude Code runs as `/audit-fix`: argument parsing, tier
selection, every layer and how to record it, the findings schema and the final report. Follow it
exactly, changing only what the table below maps. Re-read each layer's section when you reach it.

## opencode mapping

| In pipeline.md | In opencode |
|---|---|
| `/audit-fix <args>` | this command, with the arguments above |
| an Agent call with `subagent_type: <role>` | the `subagent` tool with `agent: cca-<role>` (`cca-bug-auditor`, `cca-fp-check`, `cca-fixer`, `cca-differential-review`, `cca-architect-reviewer`, ...) and the complete prompt pipeline.md specifies for that role |
| launch in a SINGLE message, or in ONE message (parallel) | call the `subagent` tool once per agent in the same step: each runs in its own child session and every report comes back to you |
| `pipeline start ...` | add `--client opencode` |
| `qwen-tests.md` | `<cca-home>/qwen-tests.md` |
| the `Skill` matcher and `--print-hook` | nothing to do: opencode passes this command's arguments as typed, and the gate plugin is installed with the command |

After the audit run closes, its P1 and P2 findings are fixed one at a time, each in a run, a commit
and a pull request of its own: follow pipeline.md § The fix queue. The `continue` argument takes an
unfinished queue up again. Publish only with the commands `pipeline queue check` prints.

Run every command yourself with the shell tool. The agents' reviews are theirs: never write an
auditor's findings, a verifier's verdict or a reviewer's verdict in place of dispatching it.

## The gate

The `cca-gate` plugin runs Claude Code's guards here. It refuses a `git commit` while the run
owes a layer, an L1 auditor launched without the Step 1 brief, and any edit of the code under
audit (the edit, write and patch tools) not made by `cca-fixer`: you apply no fix yourself. When your turn ends with the
run open, or with findings still to fix in its queue, it sends the owed layers back to you as a new message, three times at most: that is
the Stop hook pipeline.md describes. A refusal arrives as a tool error or as that message. Do what
it names, or retire the run on the record with `python -m cca_checks pipeline abort --reason
"<why>"`. Never work around it: no commit through another program, no edit to the run state
under `.claude/audits/` by hand.
