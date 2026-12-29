# Documentation Map

CCA-Audit's documentation has three layers: use the tool, understand the pipeline, and inspect the
design evidence behind the deterministic verifiers.

## Start Here

| Need | Read |
|---|---|
| Install and run the tool | [README](../README.md#install) |
| Understand the audit pipeline | [Pipeline diagram](pipeline-diagram.md) |
| See the architecture, each box linked to its source | [Architecture diagram](diagrams/README.md) |
| Place a module, or see what may import what | [Layers](architecture.md) |
| Tune tiers, domain dispatch, and verifier tools | [Configuration](configuration.md) |
| Add an auditor or language backend | [Extending](extending.md) |
| Check auditor ownership boundaries | [Auditor scopes](auditor-scopes.md) |
| Review security implications | [Security policy](../SECURITY.md) |
| Know where the verifiers are blind | [Honest limits](limits.md) |

## Design Evidence

The design of record is [v3-design.md](v3-design.md). The [feature map](feature-map.md) names the
document and the test for every command, claim type, auditor and pipeline layer.

The dated plans and specs that once sat under `docs/superpowers/` were retired from the tree on
2026-11-28; the [retired records](retired-records.md) index prints each from git history. Those
still in the tree carry a banner and are kept because code, a test or evidence cites them. The
[fresh corpus benchmark](specs/2026-07-24-fresh-corpus-scale-design.md) is one; its results are in
the [benchmark README](../benchmarks/README.md).

Pre-registrations under [`preregistrations/`](preregistrations/) and reports under
[`reports/`](reports/) are evidence: frozen as written, results appended, never edited.

## Articles

- [Fluency isn't evidence](blog-fluency-isnt-evidence.md)
- [Why AI code review hallucinates](blog-why-ai-review-hallucinates.md)
- [Your AI code reviewer's benchmark is memorized](blog-benchmark-memorization-gap.md)

## Maintenance Rule

If a README claim depends on a date, result count, version, or upstream status, either make the
source link explicit or move the detail into a dated doc. README is published as the PyPI long
description, so every README link must be absolute.
