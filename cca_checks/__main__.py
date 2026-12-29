import argparse
import importlib.util
import json
import pathlib
import sys
from dataclasses import asdict

from . import languages, pipeline_cli, settle
from .property_check import run_properties

# Derived from the registry rather than restated, so a backend that adds a claim type
# reaches the CLI without a second edit here. A hand-maintained list would let
# `--claim-type panic_path` exit with an argparse usage error on a repo where the
# backend settles it perfectly well -- and a usage error is not a verdict, so the
# finding leaves the pipeline through a path that renders no evidence at all.
CLAIM_TYPES = sorted({ct for b in languages.BACKENDS for ct in b.claim_types})


def _add_claim_args(parser):
    parser.add_argument("--finding-id", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--line", type=int, required=True)
    # Informational only. Matching is line + rule granular; --symbol never
    # participates in it. Kept so callers can record what they were asking about.
    parser.add_argument("--symbol", default="")
    # Deliberately not an argparse `choices` list: an agent may name a sink class we
    # do not cover, and that must escalate to UNCERTAIN, not exit non-zero with a
    # usage error.
    parser.add_argument("--sink-class", default="")


def _capabilities(file: str) -> dict:
    """What this installation can settle about `file`, and what is missing.

    WHY THIS EXISTS. `cca-fp-check.md` is a PROMPT, and it used to enumerate the
    claim types in prose. That is a copy of the routing table living beside the real
    one, and the two drift -- the back-compat `definedness` alias below exists
    because they already did once. With a second language the copy also has to encode
    which claim types apply to which extension, and a prompt that says "Rust settles
    panic_path" on a machine with no cargo produces an agent confidently running a
    check that cannot run.

    So the prompt asks instead. `claim_types` is what the backend declares;
    `unavailable` names the ones whose tool is missing RIGHT HERE, with the reason.
    Both are reported, never silently subtracted: an agent that sees `overflow` listed
    as unavailable knows to escalate it, whereas an agent that never sees it at all
    cannot tell that from a claim type nobody supports.
    """
    backend = languages.resolve(file)
    if backend is None:
        return {"file": file, "language": None, "claim_types": [], "unavailable": {},
                "reason": f"no deterministic backend covers "
                          f"{languages.extension_of(file) or 'this extension'}"}
    unavailable = {}
    check = getattr(backend, "unavailable_claim_types", None)
    if check is not None:
        unavailable = check()
    out = {"file": file, "language": backend.name,
           "claim_types": sorted(backend.claim_types),
           "unavailable": unavailable}
    # A claim type served by a remote host (cca_checks.remote) is named with where it
    # runs, so a verdict's provenance is visible before the verdict exists.
    served = getattr(backend, "remote_claim_types", None)
    remote_map = served() if served is not None else {}
    if remote_map:
        out["remote"] = remote_map
    return out


#: The pipeline's two tools, run from inside this package. `audit-fix.md` used to run
#: `.claude/tools/<tool>.py` when that file existed, and a gitignored `.claude/` from an
#: older install then ran months-old tools under new prose, with no warning.
_TOOLS = {"scorecard": "cca_scorecard.py", "tautology": "cca_tautology_check.py"}


def _run_tool(name: str, args: list[str]) -> int:
    """Run a packaged tool's `main` with `args` verbatim; its exit code is ours.

    By path, like `pipeline_state._load_core`: `plugin/tools/` is not a package (its
    tests import the tools as bare modules), and the same files ship as scripts.
    """
    path = pathlib.Path(__file__).resolve().parent / "plugin" / "tools" / _TOOLS[name]
    module_name = f"_cca_checks_tool_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the {name} tool from {path}")
    module = importlib.util.module_from_spec(spec)
    # Registered before it runs: a dataclass looks its module up in sys.modules.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return int(module.main(args))


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cca_checks")
    sub = p.add_subparsers(dest="cmd", required=True)

    # Listed here so `--help` shows them; `main` dispatches them before parsing.
    for name, filename in _TOOLS.items():
        tool = sub.add_parser(
            name, add_help=False,
            help=f"run the packaged {filename} with the remaining arguments",
        )
        tool.add_argument("args", nargs=argparse.REMAINDER)

    c = sub.add_parser("check", help="settle a claim with a deterministic checker")
    c.add_argument("--claim-type", required=True, choices=CLAIM_TYPES)
    _add_claim_args(c)

    # Back-compat alias. cca-fp-check.md is *copied* into .claude/agents/ while
    # cca_checks is *pip-installed*; the two can drift. This makes that harmless.
    d = sub.add_parser("definedness", help="alias for: check --claim-type definedness")
    _add_claim_args(d)

    r = sub.add_parser("repro")
    r.add_argument("--finding-id", required=True)
    r.add_argument("--test", required=True)
    r.add_argument("--expect-error", default=None)

    n = sub.add_parser("numeric", help="settle a numeric claim by running declared properties")
    n.add_argument("--finding-id", required=True)
    n.add_argument("--test", required=True)

    k = sub.add_parser("capabilities",
                       help="which claim types can be settled about a file, here")
    k.add_argument("--file", required=True)

    dm = sub.add_parser("domains", help="Step 0.5's domain flags for the audited files")
    dm.add_argument("paths", nargs="*", help="files to scan (with --diff: limit the diff to)")
    dm.add_argument("--diff", metavar="REV", default=None,
                    help="scan what `git diff REV` changes instead of whole files")

    bg = sub.add_parser("bugs", add_help=False,
                        help="cross-project ledger of the bugs CCA fixed (see: bugs backfill -h)")
    bg.add_argument("bugs_args", nargs=argparse.REMAINDER)

    pipeline_cli.add_parser(sub)

    qt = sub.add_parser("qwen-tests", add_help=False,
                        help="bounded remote tests and signed CCA proof receipts")
    qt.add_argument("qwen_args", nargs=argparse.REMAINDER)

    fa = sub.add_parser("fixaudit", add_help=False,
                        help="the fix audit layer L5.4: check, journal, record")
    fa.add_argument("fixaudit_args", nargs=argparse.REMAINDER)
    return p


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "qwen-tests":
        from .qwen_tests import main as qwen_main

        return qwen_main(argv[1:])
    if argv and argv[0] == "fixaudit":
        from .fixaudit_record import main as fixaudit_main

        return fixaudit_main(argv[1:])
    if argv and argv[0] in _TOOLS:
        # Before argparse, so every remaining word reaches the tool untouched, flags
        # included (`--json`, `--record`, `--proof A=B`, `--help`).
        return _run_tool(argv[0], argv[1:])
    a = _build_parser().parse_args(argv)
    if a.cmd == "bugs":
        from .bugs.__main__ import main as bugs_main

        return bugs_main(a.bugs_args)
    if a.cmd == "pipeline":
        return pipeline_cli.run(a)
    if a.cmd == "domains":
        from .domains import DomainsError, detect

        try:
            print(json.dumps(detect(".", a.paths, a.diff)))
        except DomainsError as exc:
            print(json.dumps({"error": str(exc)}))
            return 2
        return 0
    if a.cmd == "capabilities":
        # Not a Verdict: this reports what the installation can do, not what is true
        # of the code, and giving it a verdict shape would let it be mistaken for one.
        print(json.dumps(_capabilities(a.file)))
        return 0
    if a.cmd == "check":
        v = settle._check(a.claim_type, a)
    elif a.cmd == "definedness":
        v = settle._check("definedness", a)
    elif a.cmd == "numeric":
        v = run_properties(a.finding_id, a.test)
    else:
        v = settle._repro(a)
    print(json.dumps(asdict(v)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
