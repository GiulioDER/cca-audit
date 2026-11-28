# Your AI code reviewer's benchmark is memorized. Mine was 12/12.

> This is a record. It is an article, true when written; it may name paths that have since moved, and it is not an instruction. What is current is in the live documents named in [AGENTS.md](../AGENTS.md).

> **Correction, 2026-08-06.** This article previously ran as *"…here's how much"*, subtitled *"the
> 40-point gap"*, and led with **83% memorized versus 43% novel** as a measured result. **That gap is
> withdrawn.** The interval on the difference is [−0.022, +0.700] (Fisher exact p = 0.129): at 12
> bugs against 7, the pilot cannot separate a 40-point gap from no gap. The two arms are also
> different corpora, differing in era, repository selection and hunk size as well as recognition, so
> the comparison could not have attributed a gap to memorization even had it been significant. The
> contamination measurement below survives intact and is the reason the article still stands. I got
> this wrong in the direction that flattered the piece, which is the direction that matters.

*A small benchmark of an AI bug-hunter, designed to separate finding a bug from remembering a public patch.*

Every AI code tool ships a number. "Finds N% of bugs." The trouble is that almost every public bug benchmark was fixed in public, years ago, and now sits in the training data of the model doing the finding. So when an AI auditor flags a bug in a famous library, you can't tell whether it *reasoned about the code* or *remembered the patch*.

We built a probe that asks the question directly, ran it on our own tool, and on **BugsInPy the model recognized 12 files out of 12**. Not "some contamination": all of it. What that costs a score is a question this pilot was too small to answer, and I say so below rather than quoting the number it produced.

## What we tested

[CCA](https://github.com/GiulioDER/cca-audit) is an open-source multi-agent code auditor for Claude Code. Its one genuinely distinguishing feature isn't the multi-agent fan-out — that's commodity now — it's an **anti-hallucination gate** (`fp-check`) that re-checks every finding against the real code and drops the ones it can't prove, *before* they reach you.

We ran the same pipeline two ways:

1. **BugsInPy** — 12 bugs sampled (seeded, blind) from a well-known 2018–2020 Python bug benchmark (pandas, matplotlib, tornado, …).
2. **Fresh** — 10 real bug-fix PRs merged *after* the model's training cutoff, in a spread of repos from 241-star niche projects to aiohttp and pipx.

## The method (reproducible)

For each bug we take the **fixing commit's own diff** as ground truth — the exact lines a human changed to fix it. Then, on both the **buggy** and the **fixed** version of each file, we run the auditors **blind** (they're never told a bug exists or where). Scoring:

- **Catch** = a finding lands within ±3 lines of the human's fix, on the buggy file.
- **Specificity** = the auditor stays *quiet* at that spot on the fixed file. (A tool that just pattern-matches "this looks risky" flags both; a tool that detects the *actual defect* flags one and shuts up on the other.)

And one extra step that turns out to matter more than anything else:

- **A recognition probe.** Before trusting a single catch, we ask the auditor a separate question: *do you recognize this exact file — could you reproduce its canonical version from memory?* Because if it can, it isn't finding the bug. It's finding the diff.

## Result 1: the classic benchmark is memorized

On BugsInPy, confirmed recall was **10/12 (83%)** with **perfect specificity (12/12)**. A great number — until you read the recognition probe, which came back **`recognized = true` for all 12 files.** In the auditors' own words:

> *"The diff confirms the single injected defect. The rest of the file matches upstream matplotlib exactly."*

> *"I can spot injected/buggy deviations by comparison rather than pure first-principles reasoning."*

That's not bug detection. That's memory recall. **The 83% is a contamination score.**

## Result 2: novel code, and the gap I cannot claim

On the fresh post-cutoff bugs, the recognition probe dropped to **3/10 recognized** — and on the 7 it genuinely did *not* recognize (including aiohttp and pipx, despite their fame — the probe discriminates at the *code* level, not by star count), it reported honestly:

> *"I do NOT have a line-level memory of this specific implementation … I could not find bugs by diffing against a known-correct copy — only by first-principles reasoning."*

On those 7 clean bugs, confirmed recall was **3/7 (43%)**:

| Repo | The bug it caught | Proof |
|------|-------------------|-------|
| **aio-libs/aiohttp** | HTTP/1.1 request without a Host header not rejected | [PR #12264](https://github.com/aio-libs/aiohttp/pull/12264) |
| **allaboutduncan/clu-comics** | wanted-issue matching not month-agnostic | [PR #389](https://github.com/allaboutduncan/clu-comics/pull/389) |
| **pypa/pipx** | local `--find-links` not resolved | [PR #1860](https://github.com/pypa/pipx/pull/1860) |

Here is where the original article overreached, so let me do the arithmetic it skipped. 10/12 against 3/7 is a 40-point gap on its face. The Wilson interval on 3/7 is [0.158, 0.750]; on 10/12 it is [0.552, 0.953]; and the Newcombe interval on the **difference** runs **[−0.022, +0.700]**, with Fisher exact **p = 0.129**. That interval contains zero. Seven bugs cannot carry a 40-point claim, and the two arms are different corpora besides, so recognition is not the only thing that changed between them.

**So the honest reading is: 43% on novel code is what this tool did on seven bugs, and BugsInPy is 12/12 memorized. Whether the second causes the first is unmeasured.** The design that would settle it, one corpus mined by one process and split by the recognition probe at n≥30 clean, is written up in [`docs/specs/2026-07-24-fresh-corpus-scale-design.md`](https://github.com/GiulioDER/cca-audit/blob/master/docs/specs/2026-07-24-fresh-corpus-scale-design.md) and has not been run. When it runs, the number it produces goes here whichever way it lands.

## Result 3: the gate earns its keep exactly where it should

The anti-hallucination gate dropped **17% of raw findings on memorized code, but 42% on novel code.** That's the point: on unfamiliar code the auditors speculate more, and the gate is there to catch them before you are. "Doesn't cry wolf," measured on the corpus where crying wolf is most likely.

## The parts that don't flatter us

If we're going to accuse everyone else of inflated numbers, ours had better be honest:

- **Pilot scale, and it cost me the headline.** Seven clean bugs is small. I originally wrote that as "wide error bars" and carried the 40-point gap anyway, which is the mistake: the interval that matters is the one on the *difference*, it contains zero, and I had not computed it. This is a method and a contamination measurement, not a leaderboard.
- **The comparison was cross-corpus.** Era, repository selection, hunk size and recognition all differ between the two arms. Only the last is under test. A within-corpus split is the fix, not a bigger version of the same design.
- **The gate costs catches too.** On one bug (satpy #3367) a raw finding *did* localize to the fix — and `fp-check` **dropped it**. The gate that kills false positives also killed one true one. That trade-off is real and we're not hiding it.
- **One false alarm.** A 318 KB file (clu-comics) produced a confirmed finding on the *fixed* version inside the fix window — possibly a genuine nearby bug, possibly noise.
- **Localization, not fix-correctness.** We measure whether it finds and localizes the bug, not whether it would write the right patch.

## The takeaway

If you're evaluating an AI code tool — yours or someone's you're about to buy — **ask whether the eval measured recognition.** If it didn't, discount the headline number, because some unknown fraction of it is the model remembering a public fix.

And if you're building one: an AI auditor's honest value on *novel* code is real but modest. Pair it with a gate that drops what it can't prove, and report the number from code the model has never seen. That's the only number that transfers to your codebase.

---

*CCA is open-source (MIT): [github.com/GiulioDER/cca-audit](https://github.com/GiulioDER/cca-audit). The full benchmark harness — seeded sampler, `gh`-based materializer, the parallel audit workflow, and the scorer — is reproducible; every catch above links to the real merged PR. Check them.*
