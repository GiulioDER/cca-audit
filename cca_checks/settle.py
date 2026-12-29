"""Settling one claim: the checker for its file and claim type, or the runner for its repro test."""

from __future__ import annotations

import os

from . import languages
from .cargo_repro import run_repro as run_cargo_repro
from .claim import Claim, Verdict, make_verdict
from .repro_runner import run_repro
from .toolpath import _is_inside

# WHY THE LANGUAGE IS RESOLVED HERE AND NOT PER-CHECKER. It used to be per-checker,
# and it was enforced in two places out of five: `clock_check` and `semgrep_check`
# test `.endswith(".py")`, `type`/`nullability` fail closed only because the
# blindness probe escalates when `ast.parse` chokes on non-Python, and `definedness`
# -- exempt from that probe by TYPE_DEPENDENT_CLAIMS -- had nothing. pyright parses a
# `.rs` file as Python, emits syntax errors that fall under no rule we match, and
# `verdict_for_claim` falls through to a confident FALSE_POSITIVE carrying
# `source: pyright`. That artifact may not be overturned downstream, so a real defect
# is dropped and the file is closed on it.
#
# A guarantee each checker has to remember to implement is one the next checker ships
# without. Resolving the language once, here, is what makes it structural: see
# `cca_checks/languages/__init__.py`, which owns the extension table.


def _validate_coordinate(file: str, line: int, finding_id: str) -> Verdict | None:
    """Reject a claim coordinate that cannot be settled. None means "usable".

    A coordinate no diagnostic can ever match must NOT reach the checkers, because
    every checker reads "no diagnostic here" as evidence and issues a confident
    FALSE_POSITIVE carrying an authoritative `source`. A hallucinated line number --
    the exact failure this gate exists to catch -- would therefore be rewarded with
    a refutation on a file that provably contains the defect. Escalating instead
    keeps "we could not check" distinct from "we checked and found nothing".

    Directories are refused for a second reason: pyright analyzes a directory
    happily and returns diagnostics for every file in it, while diagnostic matching
    is line-based, so a directory argument lets one file's diagnostic confirm a
    claim about another.
    """
    def bad(why: str) -> Verdict:
        return make_verdict(finding_id, "UNCERTAIN", f"{why}; escalated", "llm")

    if not os.path.exists(file):
        return bad(f"claim file {file!r} does not exist")
    if os.path.isdir(file):
        return bad(f"claim file {file!r} is a directory, not a file")
    resolved = os.path.realpath(file)
    if not _is_inside(resolved, os.path.realpath(os.getcwd())):
        # Analyzing outside the audit root is never something a finding about this
        # repo needs, and the file path originates from LLM output derived from
        # untrusted repo content.
        return bad(f"claim file {file!r} resolves outside the audit root")
    if line < 1:
        return bad(f"claim line {line} is not a valid 1-based line number")
    try:
        with open(file, "rb") as fh:
            total = sum(1 for _ in fh)
    except OSError as exc:
        return bad(f"claim file {file!r} could not be read ({exc.__class__.__name__})")
    if line > total:
        return bad(f"claim line {line} is past the end of {file!r} ({total} lines)")
    return None


def _resolve_backend(file: str, claim_type: str, finding_id: str):
    """(backend, None) when this claim can be settled, (None, Verdict) when it cannot.

    Two distinct refusals, because they mean different things to whoever reads the
    escalation: no backend covers the language at all, versus a backend that covers
    the language but does not claim to settle THIS claim type. The second is the one
    that keeps a future claim type safe -- it is unsupported by every backend until
    its author opts each one in, rather than defaulting into a checker built for a
    different language.
    """
    def bad(why: str):
        return None, make_verdict(finding_id, "UNCERTAIN", f"{why}; escalated", "llm")

    backend = languages.resolve(file)
    if backend is None:
        ext = languages.extension_of(file) or "extension-less"
        return bad(f"no deterministic backend covers the {ext} language "
                   f"({os.path.basename(file)}); a tool that cannot read this file "
                   f"cannot be meaningfully silent about it either")
    if claim_type not in backend.claim_types:
        return bad(f"the {backend.name} backend does not settle {claim_type!r} claims "
                   f"(it settles: {', '.join(sorted(backend.claim_types))})")
    return backend, None


def _check(claim_type: str, args) -> Verdict:
    # Coordinate first, language second, and the order is load-bearing for the
    # MESSAGE rather than the verdict -- both gates escalate, so either order is
    # equally safe, but a directory or a missing file has no meaningful extension
    # and would otherwise be reported as an unsupported language, which sends the
    # reader looking for a backend to install instead of at the typo in the path.
    # Neither gate runs an analyzer, so nothing is executed against an unsupported
    # language by checking the coordinate first.
    invalid = _validate_coordinate(args.file, args.line, args.finding_id)
    if invalid is not None:
        return invalid
    backend, unsupported = _resolve_backend(args.file, claim_type, args.finding_id)
    if unsupported is not None:
        return unsupported
    assert backend is not None
    claim = Claim(args.finding_id, args.file, args.line, claim_type,
                  proposition=args.symbol, sink_class=args.sink_class)
    return backend.settle(claim)


#: Which repro runner drives a generated test, by the test file's own extension.
#: Keyed on the TEST rather than looked up through the language registry, because a
#: repro is a file the caller wrote -- there is no claim coordinate to resolve, and a
#: `.rs` test is run by cargo whatever the finding was about.
_REPRO_RUNNERS = {".py": run_repro, ".rs": run_cargo_repro}


def _repro(args) -> Verdict:
    """Dispatch a repro to the runner for the test file's language.

    An unrecognised extension escalates rather than defaulting to pytest. Handing a
    `.rs` file to `python -m pytest` yields a collection error, and a collection
    error is a non-zero exit -- which the pytest runner would then have to tell apart
    from a genuine failure. Refusing up front is both clearer and safer.
    """
    ext = os.path.splitext(args.test)[1].lower()
    runner = _REPRO_RUNNERS.get(ext)
    if runner is None:
        return make_verdict(
            args.finding_id, "UNCERTAIN",
            f"no repro runner for a {ext or 'extension-less'} test file "
            f"({os.path.basename(args.test)}); supported: "
            f"{', '.join(sorted(_REPRO_RUNNERS))}; escalated", "llm")
    return runner(args.finding_id, args.test, args.expect_error)
