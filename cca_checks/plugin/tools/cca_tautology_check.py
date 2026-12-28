#!/usr/bin/env python3
"""CCA red-state proof — the tautological-test detector.

A red→green test is the pipeline's evidence that a fix resolved a real defect. But
a test written *after* the fix can pass against the pre-fix code too, in which case
it proves nothing and the "verified" fix is unverified. This is the reward-hacking
surface of the fix stage: the cheapest way to make L5 green is to write a test that
was never red.

This tool settles it by execution instead of by reading the test:

    snapshot   save pre-fix content of the files about to be edited (run at L4 start)
    verify     restore that content, re-run each claimed proof test, assert it FAILS,
               then put the fixed content back

Three verdicts, not two — because "did not pass" is not the same as "proved the bug":

  RED           failed pre-fix with a real test failure   -> genuine proof
  TAUTOLOGICAL  PASSED pre-fix                            -> proves nothing; fix unverified
  INCONCLUSIVE  errored / not collected pre-fix           -> cannot tell a defect-pin from
                                                             an unrelated breakage (e.g. the
                                                             test imports a symbol the fix
                                                             introduced). Must be reported,
                                                             never counted as proof.
  UNPROVEN      an access-control proof that does not  -> the red state may come from a
                request the real route as a refused       direct handler call or a broken
                user, with the owner's same request       request, not from the missing
                passing before and after the fix          check. Not proof.

SAFETY: the working tree is mutated only between the stash and the restore, both
guarded by try/finally, and the restore is verified by hash. The fixed content is
copied to the snapshot dir BEFORE any revert, so it is recoverable even on a hard
kill — the recovery path is printed if the hash check ever fails.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

DEFAULT_SNAPDIR = Path(".claude/audits/.prefix_snapshot")
MANIFEST = "manifest.json"
IN_PROGRESS = "verify-in-progress"

RED, TAUTOLOGICAL, INCONCLUSIVE = "RED", "TAUTOLOGICAL", "INCONCLUSIVE"
UNPROVEN = "UNPROVEN"

#: What an access-control proof declares, one `--<name> KEY=VALUE` flag each.
ACCESS_FIELDS = ("route", "intruder", "owner", "control")
_CONTAINMENT_FAILURE_CHARS = 512


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@dataclass
class ProofResult:
    finding: str
    nodeid: str
    verdict: str
    detail: str
    snapdir: str = ""   # the snapshot it was judged against; empty for a proof judged elsewhere
    access: dict | None = None   # an access-control proof's route, users and control
    containment: dict | None = None

    @property
    def is_proof(self) -> bool:
        return self.verdict == RED


# ---------------------------------------------------------------- snapshot

def cmd_snapshot(files: list[Path], snapdir: Path) -> int:
    # The rmtree below would delete fixed/, the only copy of a fix a stranded verify left.
    _refuse_if_stranded(snapdir)
    _refuse_if_any_stranded()
    if snapdir.exists():
        shutil.rmtree(snapdir)
    (snapdir / "prefix").mkdir(parents=True)
    manifest = {}
    for f in files:
        if not f.exists():
            print(f"snapshot: {f} does not exist — skipping (new file, no pre-fix state)")
            continue
        dest = snapdir / "prefix" / f
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        manifest[str(f).replace("\\", "/")] = {"sha": _sha(f)}
    (snapdir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"snapshot: stored pre-fix content of {len(manifest)} file(s) in {snapdir}")
    return 0


# ---------------------------------------------------------------- verify

# A test that references a symbol the FIX introduced blows up on name resolution
# rather than on behaviour. pytest reports that as "1 failed" (an exception in the
# test body is a failure, not an error), so the exit code alone cannot tell it apart
# from a genuine defect-pin; the test's own failure has to be read. Only that failure:
# pytest also prints captured stdout, stderr and log sections, where a handled exception
# names the same errors without being the reason the test failed (issue 145).
#
# Note this is deliberately NOT "AssertionError only": a real red->green test can
# legitimately fail pre-fix with a domain exception (an injection test failing with
# sqlite3.OperationalError is the defect manifesting). Only symbol-resolution
# failures mean the test never reached the code under test.
_UNREACHED = re.compile(r"\b(ImportError|ModuleNotFoundError|AttributeError|NameError)\b")


def _timeout_s() -> float:
    """CCA_TIMEOUT_S, the ceiling for every pytest launch; 120 s when run standalone."""
    try:
        from cca_checks import config
    except ImportError:
        return 120.0
    return config.TIMEOUT_S


def _target_python() -> str:
    """`cca_checks.interpreter.target_python`; SystemExit when it refuses or is missing."""
    try:
        from cca_checks.interpreter import target_python
    except ImportError:
        raise SystemExit("verify needs the cca_checks package to choose the project's "
                         "interpreter; run `python -m cca_checks tautology verify`") from None
    try:
        return target_python()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def _run_one(nodeid: str, extra: list[str], python: str, *,
             observations: list[dict] | None = None) -> tuple[str, str]:
    timeout = _timeout_s()
    # Output to a file, not a pipe: after a timeout, subprocess.run on Windows waits for every
    # holder of its pipes, so a process the test spawned with capture disabled kept it blocked.
    with tempfile.TemporaryDirectory() as tmp, \
            tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as log:
        report = Path(tmp) / "junit.xml"
        try:
            proc = subprocess.run(
                [python, "-m", "pytest", nodeid, "-q", "--tb=line",
                 "-p", "no:cacheprovider", f"--junitxml={report}", *extra],
                stdout=log, stderr=subprocess.STDOUT, text=True,
                # No bytecode: this runs on the reverted PRE-FIX source, and a .pyc compiled
                # from it would survive the restore and change the tree fingerprint L5 recorded.
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                # A hang-class defect hangs its test pre-fix too; without a bound the restore
                # in verify's finally never runs and the tree is left at the pre-fix code.
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return INCONCLUSIVE, f"timed out after {timeout:g} s against the pre-fix code"
        log.seek(0)
        out = log.read()
        tail = out.strip().splitlines()[-1] if out.strip() else f"(rc={proc.returncode})"
        if proc.returncode == 0 and observations is None:
            return TAUTOLOGICAL, tail
        try:
            cases = list(ElementTree.parse(report).getroot().iter("testcase"))
        except (OSError, ElementTree.ParseError):
            return INCONCLUSIVE, tail                  # pytest stopped before its report
    if observations is not None:
        observed = _containment_observation(cases, proc.returncode, _reported_test_name(nodeid))
        if observed is None:
            return INCONCLUSIVE, "expected one completed case with one containment observation"
        observations.append(observed)
        if proc.returncode == 0:
            return TAUTOLOGICAL, tail
        failure = cases[0].find("failure")
        if failure is not None:
            message = failure.get("message") or failure.text or ""
            tail = message.strip()[:_CONTAINMENT_FAILURE_CHARS]
    if not cases or any(c.find("error") is not None for c in cases):
        return INCONCLUSIVE, tail                      # not collected / collection or setup error
    failures = [f for c in cases if (f := c.find("failure")) is not None]
    if not failures:
        return INCONCLUSIVE, tail
    for failure in failures:
        m = _UNREACHED.search(f"{failure.get('message', '')}\n{failure.text or ''}")
        if m is not None:
            return INCONCLUSIVE, f"{m.group(0)} — test never reached the code under test"
    return RED, tail


def _snapshot_predates_run(man_path: Path) -> str | None:
    """The open run's id when the snapshot was written before that run started, else None.

    A run that skipped `snapshot` would otherwise be judged against an earlier run's pre-fix
    content, and a test that fails there for any reason would count as its RED proof.
    """
    try:
        from cca_checks import pipeline_state
    except ImportError:
        return None
    state = pipeline_state.load(".")
    if state is None or not state.started_utc:
        return None
    started = datetime.fromisoformat(state.started_utc.replace("Z", "+00:00")).timestamp()
    return state.run_id if man_path.stat().st_mtime < started else None


def _checked_manifest(snapdir: Path) -> dict:
    """The manifest of the snapshot at `snapdir`; SystemExit when verify must not use it."""
    man_path = snapdir / MANIFEST
    if not man_path.exists():
        raise SystemExit(f"no snapshot at {snapdir} — run `snapshot` at Layer 4 start "
                         f"BEFORE applying fixes, or the pre-fix state is unrecoverable")
    manifest = json.loads(man_path.read_text(encoding="utf-8"))
    if not manifest:
        raise SystemExit(f"snapshot at {snapdir} is empty — nothing to prove red against")
    older = _snapshot_predates_run(man_path)
    if older is not None:
        raise SystemExit(
            f"the snapshot at {snapdir} was taken before run {older} started, so it holds "
            f"another run's pre-fix content; take `snapshot` at Layer 4 of this run, before "
            f"its first edit"
        )

    _refuse_if_stranded(snapdir)
    return manifest


def _refuse_if_stranded(snapdir: Path) -> None:
    fixed_dir = snapdir / "fixed"
    in_progress = snapdir / IN_PROGRESS
    if in_progress.exists():
        # A verify stopped before its restore (a kill, a tool timeout, a failed copy) leaves
        # the tree at pre-fix content and the only copy of the fix in fixed/; stashing the
        # tree again would overwrite that copy.
        raise SystemExit(
            f"a previous verify did not restore the fixed content, so the working tree may "
            f"still hold the pre-fix code and the fix is only in {fixed_dir}. Recover it with "
            f"`cp -r {fixed_dir}/. .`, then delete {in_progress} and run verify again"
        )


def _refuse_if_any_stranded() -> None:
    # A killed verify of any snapshot (an earlier pass's, say) left its files reverted and
    # its fix only in its fixed/; stashing or snapshotting the tree now would take that
    # reverted copy as the fix or as the pre-fix content.
    for sentinel in sorted(Path(".claude/audits").rglob(IN_PROGRESS)):
        _refuse_if_stranded(sentinel.parent)


def _verify_against(snapdir: Path, manifest: dict, proofs: list[tuple[str, str]],
                    extra: list[str], python: str,
                    controls: dict[str, str] | None = None) -> list[ProofResult]:
    snapshot_sha = ""
    if controls:
        snapshot_sha = _containment_snapshot(snapdir, manifest)
        sources = {Path(file).resolve() for file in manifest}
        for finding, nodeid in proofs:
            control = controls.get(finding.strip().upper())
            if control and any(_test_node(node)[0] in sources for node in (nodeid, control)):
                raise ValueError(
                    "a path-containment snapshot cannot include its proof test sources"
                )
    fixed_dir = snapdir / "fixed"
    in_progress = snapdir / IN_PROGRESS
    if fixed_dir.exists():
        shutil.rmtree(fixed_dir)
    fixed_dir.mkdir(parents=True)

    live = [Path(r) for r in manifest]
    # Stash the FIXED content first so it survives a hard kill.
    for rel in live:
        dest = fixed_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rel, dest)
    in_progress.write_text("verify reverted the tree; removed after a verified restore\n",
                           encoding="utf-8")

    results: list[ProofResult] = []
    in_flight: BaseException | None = None
    try:
        for rel in live:                                   # revert to pre-fix
            shutil.copy2(snapdir / "prefix" / rel, rel)
        for finding, nodeid in proofs:
            control = (controls or {}).get(finding.strip().upper())
            if control is None:
                verdict, detail = _run_one(nodeid, extra, python)
                results.append(ProofResult(finding, nodeid, verdict, detail, snapdir.as_posix()))
                continue
            before, observed = _observe_containment(nodeid, RED, python, extra)
            _, allowed = _observe_containment(control, TAUTOLOGICAL, python, extra)
            receipt = {"control": control, "snapshot_sha256": snapshot_sha,
                       "before_exclusion": observed, "before_control": allowed,
                       "before_failure": before if observed is not None else ""}
            results.append(ProofResult(finding, nodeid, UNPROVEN, before, snapdir.as_posix(),
                                       containment=receipt))
    except BaseException as exc:
        # Kept for the message: a SystemExit raised below replaces it, and a CLI user would
        # otherwise never see what stopped the proofs.
        in_flight = exc
        raise
    finally:
        bad = []
        copy_error: OSError | None = None
        for rel in live:                                   # ALWAYS restore
            try:
                shutil.copy2(fixed_dir / rel, rel)
            except OSError as exc:
                # A locked file (Windows) must still reach the recovery message below, and
                # the other files still get their restore.
                copy_error = copy_error or exc
                bad.append(str(rel))
                continue
            if _sha(rel) != _sha(fixed_dir / rel):
                bad.append(str(rel))
        if bad:
            # Stop here: a later snapshot would stash this tree as the fix, and one sharing
            # this directory would overwrite fixed/, the only copy of it.
            during = f" after {in_flight!r} stopped the proofs" if in_flight else ""
            failure = SystemExit(f"\n*** RESTORE FAILED for {bad}{during}; the fix is only in "
                                 f"{fixed_dir}. Recover it with:\n***   cp -r {fixed_dir}/. .\n"
                                 f"*** then delete {in_progress} and run verify again")
            failure.__cause__ = copy_error   # None when every copy ran and a hash differed
            raise failure
        in_progress.unlink()
    return results


def verify(proofs: list[tuple[str, str] | tuple[str, str, Path | None]],
           snapdir: Path = DEFAULT_SNAPDIR,
           extra_pytest: list[str] | None = None, *,
           controls: dict[str, str] | None = None) -> list[ProofResult]:
    """Judge each proof against its snapshot: its third element when given, else `snapdir`.

    A fix made for a fix audit finding is proved against the tree that pass audited, since
    the bug it fixes did not exist before Layer 4.
    """
    extra = extra_pytest or []
    # Keyed by the resolved path: one directory under two spellings is one snapshot, since a
    # second cycle over it would replace its fixed/ with whatever the first left in the tree.
    groups: dict[Path, tuple[Path, list[tuple[int, str, str]]]] = {}
    for i, (finding, nodeid, *own) in enumerate(proofs):
        if len(own) > 1:
            raise ValueError(f"a proof is (finding, nodeid[, snapdir]), got {2 + len(own)} "
                             f"elements for {finding}")
        where = Path(own[0] if own and own[0] is not None else snapdir)
        groups.setdefault(where.resolve(), (where, []))[1].append((i, finding, nodeid))
    if not groups:
        groups[Path(snapdir).resolve()] = (Path(snapdir), [])
    # Every snapshot is checked before any file is reverted, so a refusal never strands one.
    manifests = {key: _checked_manifest(where) for key, (where, _) in groups.items()}
    _refuse_if_any_stranded()
    python = _target_python()
    ordered: dict[int, ProofResult] = {}
    # One snapshot at a time, each restored before the next stashes the tree: a crash then
    # leaves no other snapshot's files reverted, and a file two snapshots share is stashed
    # as the fixed content, never as another snapshot's pre-fix copy.
    for key, (where, group) in groups.items():
        nodes = [(finding, nodeid) for _, finding, nodeid in group]
        selected = {finding.strip().upper(): controls[finding.strip().upper()]
                    for finding, _ in nodes if controls and finding.strip().upper() in controls}
        done = _verify_against(where, manifests[key], nodes, extra, python, selected)
        ordered.update((i, r) for (i, _, _), r in zip(group, done, strict=True))
    return [ordered[i] for i in sorted(ordered)]


# ---------------------------------------------------------------- access control

def _test_source(nodeid: str, *, function_only: bool = False) -> str | None:
    """The source of the test function `nodeid` names, signature and fixtures included;
    None when it is not a Python test this can find."""
    path, *names = nodeid.split("::")
    if not names or not path.endswith(".py"):
        return None
    names[-1] = names[-1].split("[", 1)[0]          # a parametrize id is not part of the name
    try:
        text = Path(path).read_text(encoding="utf-8")
        tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError):
        return None
    scope: list[ast.stmt] = tree.body
    found: ast.AST | None = None
    for name in names:
        found = next((n for n in scope if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name), None)
        if found is None:
            return None
        scope = found.body
    if function_only and not isinstance(found, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    return ast.get_source_segment(text, found) if found is not None else None


def _access_problem(result: ProofResult, decl: dict[str, str]) -> str | None:
    """Why the declaration does not show a route-level refusal; None when its text does.

    Checked from the declaration and the two tests' source, before anything runs: the refusal
    test must request the declared route as the intruder, and the control must request it as
    the owner, so a test that calls the handler directly never counts.
    """
    missing = [f"--{name}" for name in ACCESS_FIELDS if not decl.get(name, "").strip()]
    if missing:
        return (f"access-control finding with no route proof declared (missing "
                f"{', '.join(missing)}): its test must request the real route as a user who "
                "must be refused, with the owner's same request as a control. A target with "
                "no route harness leaves this fix unproven")
    route, intruder, owner, control = (decl[name].strip() for name in ACCESS_FIELDS)
    if intruder == owner:
        return f"--intruder and --owner must name two different users, both are {intruder!r}"
    if control == result.nodeid:
        return "--control must be another test than the refusal itself, not its own test"
    for nodeid, user, role in ((result.nodeid, intruder, "refusal"),
                               (control, owner, "control")):
        source = _test_source(nodeid)
        if source is None:
            return f"cannot read the source of the {role} test {nodeid} to check its request"
        for needle, what in ((route, "route"), (user, "user")):
            if needle not in source:
                return (f"the {role} test {nodeid} never names the declared {what} "
                        f"{needle!r}; it must make the request through the route as that user")
    return None


def judge_access(results: list[ProofResult], decls: dict[str, dict[str, str]],
                 keys: set[str], snapdir: Path = DEFAULT_SNAPDIR) -> list[ProofResult]:
    """Hold each proof of an access-control fix to the route rule; others come back unchanged.

    `keys` are the proof keys (fix and finding ids, upper case) of the run's access-control
    findings; a proof that declares any field in `decls` is judged too. A RED proof stays RED
    only when its declaration holds (`_access_problem`) and its control test passes against
    the pre-fix code and against the fixed code: the owner's request works before the fix,
    so the red state is the missing check, and still works after it, so the fix did not refuse
    everyone. Otherwise it is UNPROVEN, never passed.
    """
    out: list[ProofResult] = []
    for r in results:
        key = r.finding.strip().upper()
        decl = decls.get(key, {})
        if key not in keys and not decl:
            out.append(r)
            continue
        access = {name: decl[name].strip() for name in ACCESS_FIELDS if decl.get(name)}
        judged = ProofResult(r.finding, r.nodeid, r.verdict, r.detail, r.snapdir, access)
        if r.verdict == RED:
            problem = _access_problem(r, decl) or _control_problem(r, access["control"],
                                                                   snapdir)
            if problem is not None:
                judged.verdict, judged.detail = UNPROVEN, problem
        out.append(judged)
    return out


def _control_problem(r: ProofResult, control: str, snapdir: Path) -> str | None:
    """Why the owner's control does not pass before and after the fix; None when it does."""
    where = Path(r.snapdir) if r.snapdir else snapdir
    [before] = verify([(r.finding, control, where)], snapdir)
    if before.verdict != TAUTOLOGICAL:          # TAUTOLOGICAL here means it passed pre-fix
        return (f"the owner's control {control} does not pass before the fix ({before.detail}), "
                "so the refusal is not shown to come from the missing check")
    after, detail = _run_one(control, [], _target_python())
    if after != TAUTOLOGICAL:
        return (f"the owner's control {control} does not pass after the fix ({detail}): "
                "the fix refuses the owner too")
    return None


def _class_proof_aliases(defect_class: str) -> dict[str, set[str]]:
    """Map proof keys to their recorded findings of the requested class, upper case.

    Empty with no open run or no package. Path-containment findings need a recorded L2.
    Raises ValueError when a required stored layer cannot be read.
    """
    try:
        from cca_checks import layer_outputs, pipeline_state
    except ImportError:
        return {}
    state = pipeline_state.load(".")
    if state is None or (defect_class == "path-containment" and "L2" not in state.layers):
        return {}
    findings = {str(f["id"]).strip().upper() for f in pipeline_state._stored_l2(state, ".")
                if f.get("defect_class") == defect_class}
    stored = pipeline_state._stored_json(state, "L4", ".")
    fixes = layer_outputs.l4_fixes(stored) if stored is not None else []
    aliases = {finding: {finding} for finding in findings}
    for fix in fixes:
        finding = (fix.get("finding") or fix.get("finding_id", "")).strip().upper()
        fix_id = (fix.get("fix_id") or "").strip().upper()
        if fix_id and finding in findings:
            aliases.setdefault(fix_id, set()).add(finding)
    return aliases


def _class_proof_keys(defect_class: str) -> set[str]:
    return set(_class_proof_aliases(defect_class))


def _access_control_keys() -> set[str]:
    return _class_proof_keys("access-control")



# ---------------------------------------------------------------- path containment

_CONTAINMENT_PROPERTY = "cca_path_containment"
_CONTAINMENT_PHASES = {
    "before_exclusion": "accepted",
    "after_exclusion": "refused",
    "before_control": "accepted",
    "after_control": "accepted",
}
_UID = re.compile(r"uid:(?:0|[1-9][0-9]{0,9})")
_SID = re.compile(r"S-1-(?:0|[1-9][0-9]{0,14})(?:-(?:0|[1-9][0-9]{0,9})){1,15}")


def _principal_kind(name: str) -> str:
    if _UID.fullmatch(name) and int(name[4:]) < 2**32 - 1:
        return "uid"
    if _SID.fullmatch(name):
        authority, *parts = (int(value) for value in name[4:].split("-"))
        if authority < 2**48 and all(part < 2**32 for part in parts):
            return "sid"
    return ""


def _valid_observation(data: object) -> bool:
    if not isinstance(data, dict) or set(data) != {"entry_point", "request", "outcomes"}:
        return False
    if not all(isinstance(data[key], str) and data[key].strip()
               for key in ("entry_point", "request")):
        return False
    outcomes = data["outcomes"]
    if not isinstance(outcomes, dict) or len(outcomes) != 2:
        return False
    if not all(isinstance(key, str) and value in ("accepted", "refused")
               for key, value in outcomes.items()):
        return False
    first, second = (_principal_kind(key) for key in outcomes)
    return bool(first) and first == second


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate containment observation key")
    return result


def _containment_observation(cases: list[ElementTree.Element], returncode: int,
                             test_name: str | None = None) -> dict | None:
    if len(cases) != 1 or returncode not in (0, 1):
        return None
    case = cases[0]
    if test_name is not None and case.get("name") != test_name:
        return None
    if case.find("skipped") is not None or case.find("error") is not None:
        return None
    if len(case.findall("failure")) != returncode:
        return None
    props = [prop for prop in case.findall("./properties/property")
             if prop.get("name") == _CONTAINMENT_PROPERTY]
    if len(props) != 1:
        return None
    try:
        data = json.loads(props[0].get("value", ""), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        return None
    return data if _valid_observation(data) else None


def _observe_containment(nodeid: str, expected: str, python: str,
                         extra: list[str] | None = None) -> tuple[str, dict | None]:
    observed: list[dict] = []
    actual, detail = _run_one(nodeid, [*(extra or []), "-o", "junit_family=xunit1"],
                              python, observations=observed)
    return detail, observed[0] if actual == expected and len(observed) == 1 else None


def _containment_snapshot(snapdir: Path, manifest: dict | None = None) -> str:
    try:
        content = (snapdir / MANIFEST).read_bytes()
        annotation = json.loads(content)
        if not isinstance(annotation, dict) or not annotation or (
            manifest is not None and annotation != manifest
        ):
            raise ValueError("snapshot manifest changed or is invalid")
        prefix = (snapdir / "prefix").resolve()
        for rel, item in annotation.items():
            local = Path(rel)
            prior = (prefix / local).resolve()
            if (not local.parts or local.anchor or ".." in local.parts
                    or not local.resolve().is_relative_to(Path.cwd())
                    or not prior.is_relative_to(prefix)
                    or not isinstance(item, dict) or item.get("sha") != _sha(prior)):
                raise ValueError("snapshot files do not match the manifest")
    except (OSError, ValueError, RecursionError, RuntimeError) as exc:
        raise ValueError(f"cannot verify the path-containment snapshot {snapdir}: {exc}") from exc
    return hashlib.sha256(content).hexdigest()


def _containment_tree() -> str:
    from cca_checks import layer_outputs, pipeline_state

    state = pipeline_state.load(".")
    if state is None or state.tier not in layer_outputs.PATH_CONTAINMENT_TIERS:
        raise ValueError("path-containment proofs need an open STANDARD or DEEP run")
    tree = pipeline_state.current_tree(state, ".")
    if tree is None:
        raise ValueError("cannot fingerprint the current path-containment proof tree")
    return tree


def _test_node(nodeid: str) -> tuple[Path, str]:
    path, sep, selector = nodeid.partition("::")
    function = selector.partition("[")[0]
    if not sep or not path or not all(part.isidentifier() for part in function.split("::")):
        raise ValueError("path-containment requires a specific pytest test node")
    return Path(path).resolve(), selector


def _reported_test_name(nodeid: str) -> str:
    function, bracket, parameter = nodeid.partition("::")[2].partition("[")
    return function.rsplit("::", 1)[-1] + bracket + parameter


def _bound_test_node(node: tuple[Path, str]) -> str:
    from cca_checks import pipeline_state

    path, selector = node
    root = Path.cwd().resolve()
    if not path.is_relative_to(root):
        raise ValueError("path-containment test files must be inside the audited tree")
    relative = path.relative_to(root)
    if relative.is_relative_to(pipeline_state.core.EXCLUDED):
        raise ValueError("path-containment test files must be visible to the tree fingerprint")
    filename = relative.as_posix()
    tracked = pipeline_state._git(root, "ls-files", "-z", "--cached", "--others",
                                  "--exclude-standard", "--", f":(literal){filename}")
    if tracked is None or tracked.returncode or not tracked.stdout:
        raise ValueError("path-containment test files must be visible to the tree fingerprint")
    definition = f"{filename}::{selector.partition('[')[0]}"
    if _test_source(definition, function_only=True) is None:
        raise ValueError("path-containment requires a named Python test function")
    return f"{filename}::{selector}"


def _containment_controls(
    specs: list[str], proofs: list, known: dict[str, set[str]],
    access_keys: set[str], decls: dict[str, dict[str, str]],
) -> dict[str, str]:
    if any(key in known for key in decls):
        raise ValueError("path-containment proofs cannot use access-control flags")
    controls: dict[str, str] = {}
    declared: set[str] = set()
    for spec in specs:
        key, sep, node = spec.partition("=")
        key, node = key.strip().upper(), node.strip()
        if not sep or not key or not node:
            raise ValueError("--containment-control needs FINDING=NODEID")
        if key not in known or key in access_keys:
            raise ValueError("--containment-control needs a recorded path-containment finding")
        matching = [index for index, proof in enumerate(proofs)
                    if proof[0].strip().upper() == key]
        if len(matching) != 1 or key in controls:
            raise ValueError("--containment-control needs exactly one matching proof key")
        aliases = known[key]
        if len(aliases) != 1 or aliases & declared:
            raise ValueError("--containment-control needs a unique finding without alias reuse")
        index = matching[0]
        finding, selector, *snapshot = proofs[index]
        exclusion, control = _test_node(selector), _test_node(node)
        if exclusion == control:
            raise ValueError("--containment-control needs a separate test node")
        proofs[index] = (finding, _bound_test_node(exclusion), *snapshot)
        controls[key] = _bound_test_node(control)
        declared.update(aliases)
    return controls


def _containment_problem(data: dict) -> str | None:
    for phase, outcome in _CONTAINMENT_PHASES.items():
        observation = data.get(phase)
        label = phase.replace("_", " ")
        if not isinstance(observation, dict) or not _valid_observation(observation):
            return f"path-containment proof is missing a valid {label} observation"
        if set(observation["outcomes"].values()) != {outcome}:
            return f"both principals must be {outcome} in the {label} observation"
    before = data["before_exclusion"]
    if any(entry["entry_point"] != before["entry_point"]
           or set(entry["outcomes"]) != set(before["outcomes"])
           for entry in (data[phase] for phase in _CONTAINMENT_PHASES)):
        return "path-containment observations must share the same entry point and principals"
    if (before["request"] != data["after_exclusion"]["request"]
            or data["before_control"]["request"] != data["after_control"]["request"]):
        return "each path-containment request must match across both trees"
    if before["request"] == data["before_control"]["request"]:
        return "path-containment exclusion and control need distinct requests"
    failure = data.get("before_failure")
    if not isinstance(failure, str) or not 0 < len(failure) <= _CONTAINMENT_FAILURE_CHARS:
        return "path-containment proof needs the exclusion test failure message"
    return None


def _judge_containment(results: list[ProofResult], keys: set[str], tree: str) -> None:
    for result in results:
        if result.finding.strip().upper() not in keys:
            continue
        data = result.containment
        if data is None:
            result.verdict = UNPROVEN
            result.detail = "path-containment proof requires --containment-control"
            result.containment = {}
            continue
        python = _target_python()
        _, data["after_exclusion"] = _observe_containment(result.nodeid, TAUTOLOGICAL, python)
        _, data["after_control"] = _observe_containment(data["control"], TAUTOLOGICAL, python)
        problem = _containment_problem(data)
        result.verdict = UNPROVEN if problem else RED
        if problem:
            result.detail = problem
        data["tree"] = tree
    if tree and _containment_tree() != tree:
        raise ValueError("the working tree changed during path-containment proof")


def _contained_reds(results: list[ProofResult]) -> tuple[list[ProofResult], str]:
    reds = [r for r in results if r.verdict == RED]
    if not reds:
        return [], ""
    keys = _class_proof_keys("path-containment")
    contained = [r for r in reds if r.finding.strip().upper() in keys]
    if not contained:
        return [], ""
    for result in contained:
        if result.containment is None:
            raise ValueError(f"{result.finding}: path-containment needs both observed requests")
        problem = _containment_problem(result.containment)
        if problem:
            raise ValueError(f"{result.finding}: {problem}")
    tree = _containment_tree()
    for result in contained:
        data = result.containment or {}
        if data.get("tree") != tree:
            raise ValueError(f"{result.finding}: path-containment proof tree changed")
        if not result.snapdir or data.get("snapshot_sha256") != _containment_snapshot(
            Path(result.snapdir)
        ):
            raise ValueError(f"{result.finding}: path-containment proof snapshot changed")
    return contained, tree


def _saved_proof(result: ProofResult) -> dict:
    row: dict[str, object] = {
        "finding": result.finding, "nodeid": result.nodeid, "verdict": result.verdict,
    }
    if result.snapdir:
        row["snapdir"] = result.snapdir
    if result.access:
        row.update(result.access)
    if result.containment:
        row["containment"] = result.containment
    return row


def _result_json(result: ProofResult) -> dict:
    row = asdict(result)
    if result.containment is None:
        row.pop("containment")
    return row


def _require_saved_containment(contained: list[ProofResult]) -> None:
    from cca_checks import deferred, pipeline_state

    state = pipeline_state.load(".")
    if state is None:
        raise ValueError("cannot bind the saved path-containment proof to an open run")
    path = deferred.runs_dir(".") / state.run_id / "L5.6.json"
    try:
        saved = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read the saved path-containment proof") from exc
    if not isinstance(saved, list) or any(_saved_proof(r) not in saved for r in contained):
        raise ValueError("saved path-containment proof does not match the verified evidence")


def render(results: list[ProofResult]) -> str:
    out = [f"{'finding':<12} {'verdict':<14} nodeid"]
    for r in results:
        out.append(f"{r.finding:<12} {r.verdict:<14} {r.nodeid}")
    taut = [r for r in results if r.verdict == TAUTOLOGICAL]
    inc = [r for r in results if r.verdict == INCONCLUSIVE]
    out.append("")
    out.append(f"Red-state proof: {sum(r.is_proof for r in results)}/{len(results)} genuine "
               f"| tautological: {len(taut)} | inconclusive: {len(inc)}")
    if taut:
        out.append("  FAIL — these tests PASS against the pre-fix code, so they prove nothing. "
                   "Their findings are UNVERIFIED:")
        out.extend(f"    {r.finding}: {r.nodeid}" for r in taut)
    if inc:
        out.append("  WARN — these could not run against the pre-fix code (error/not collected). "
                   "Not proof; a human must look:")
        out.extend(f"    {r.finding}: {r.nodeid} — {r.detail}" for r in inc)
    unproven = [r for r in results if r.verdict == UNPROVEN]
    contained = [r for r in unproven if r.containment is not None]
    access = [r for r in unproven if r.containment is None]
    if access:
        out.append("  FAIL: these access-control proofs do not show a refusal through the "
                   "real route. Not proof:")
        out.extend(f"    {r.finding}: {r.nodeid}: {r.detail}" for r in access)
    if contained:
        out.append("  FAIL: these path-containment proofs do not establish both requests:")
        out.extend(f"    {r.finding}: {r.nodeid}: {r.detail}" for r in contained)
    return "\n".join(out)


def _l5_6_entry(results: list[ProofResult]) -> tuple[str, str]:
    red = sum(r.verdict == RED for r in results)
    taut = sum(r.verdict == TAUTOLOGICAL for r in results)
    inc = sum(r.verdict == INCONCLUSIVE for r in results)
    unproven = sum(r.verdict == UNPROVEN for r in results)
    status = "done" if taut == 0 and inc == 0 and unproven == 0 else "failed"
    detail = f"{red} RED, {taut} tautological, {inc} inconclusive"
    return status, detail + (f", {unproven} unproven" if unproven else "")


def _planned_p1() -> int:
    """CONFIRMED P1 ledger rows of the open run that need a proof, when it fixed anything.

    `--no-proofs` claims no P1 needs a proof. The ledger (Step 2.5b) records each
    verdict's canonical priority, so the claim is checked rather than taken on trust,
    whenever the run fixed anything: L3 planned fixes, L4 recorded some, or the tree
    moved off its base. The rows are written before any fix id exists, so they cannot
    say which P1 is still being fixed; a P1 parked at the attempt cap is declared with
    `--parked`, bounded by this count and written into L5.6 for the architect, who
    checks it against FIX_JOURNAL. Nothing stored names which fixes a gate parked after
    L4, so a tighter bound waits on pinned L3/L4 output shapes (U16).
    Raises ValueError for an unreadable run state, for a ledger (on STANDARD or DEEP)
    holding fewer CONFIRMED rows for the run than L2.5 confirmed (missing, emptied or
    rewritten), and for a package too old to read the ledger.
    """
    try:
        from cca_checks import pipeline_state
    except ImportError:
        return 0  # _record reports the missing package
    state = pipeline_state.load(".")
    if state is None:
        return 0
    plan = state.layers.get("L3") or {}
    to_fix = int((plan.get("counts") or {}).get("to_fix") or 0)
    current_tree = getattr(pipeline_state, "current_tree", None)  # absent before 0.11
    edited = state.fixes_applied > 0 or (
        current_tree is not None and current_tree(state, ".") != state.base_tree
    )
    if to_fix <= 0 and not edited:
        return 0
    reader = getattr(pipeline_state, "ledger_rows", None)
    if reader is None:
        raise ValueError("the installed cca_checks cannot read the ledger; reinstall it")
    verified = state.layers.get("L2.5") or {}
    confirmed = int((verified.get("counts") or {}).get("confirmed") or 0)
    rows, _ = reader(".")
    # A fix run whose verdict was carried over has no ledger row: its audit run holds it.
    carried = verified.get("source") == "carried"
    owner = state.parent if carried else state.run_id
    mine = [row for row in rows if str(row.get("run_id")) == owner
            and "verdict" in row and str(row.get("verdict")) == "CONFIRMED"]
    if state.tier not in pipeline_state.core.LIGHT_TIERS and len(mine) < confirmed:
        # L2.5 checked these rows against its counts, so fewer now means the ledger was
        # lost, emptied or rewritten; an absence of rows is not an absence of P1s.
        raise ValueError(
            f"the disposition ledger {pipeline_state.LEDGER} holds {len(mine)} CONFIRMED "
            f"row(s) for run {owner} but L2.5 confirmed {confirmed}; the zero-proof "
            "claim cannot be checked"
        )
    if carried:
        mine = [row for row in mine if row.get("finding_id") == state.finding]
    # A queued finding is fixed, and proved, in a run of its own.
    stored_plan = pipeline_state._stored_json(state, "L3", ".")
    queued = stored_plan.get("queue", []) if isinstance(stored_plan, dict) else []
    mine = [row for row in mine if row.get("finding_id") not in queued]
    by_ledger = sum(1 for row in mine if str(row.get("priority", "")).upper() == "P1")
    # The ledger's priority is written by hand and record L2.5 does not check it against L2,
    # so the run's own stored L2 and L2.5 are counted too, and the larger count holds.
    l2 = pipeline_state._stored_l2(state, ".")
    l25 = pipeline_state._stored_l25(state, ".", [r["id"] for r in l2])
    stored = sum(1 for r in l2 if r["priority"] == "P1" and l25.get(r["id"]) == "CONFIRMED"
                 and r["id"] not in queued)
    return max(by_ledger, stored)


def _owed_fix_audit_proofs() -> list[str]:
    """The open run's fix audit rows whose repair is still in the tree and needs a proof
    (`fixaudit_record.owed_proofs`). Raises ValueError for an unreadable run state or kept pass,
    and for a fix audit report that cannot be built."""
    try:
        from cca_checks import fixaudit_record, pipeline_state
    except ImportError:
        return []  # _record reports the missing package
    state = pipeline_state.load(".")
    if state is None:
        return []
    return fixaudit_record.owed_proofs(Path("."), state)


def _save_proofs(results: list[ProofResult]) -> None:
    """Keep each proof's verdict beside the run's other outputs: runs/<run_id>/L5.6.json.

    Merged into the file a previous `verify --record` of this run wrote: a proof re-run
    now replaces its earlier entry, and one not re-run keeps it.

    The L5.6 entry holds only counts and run-state.json is deleted at close, so without
    this file nothing after the run can tell which finding was proved red (the bug ledger
    needs exactly that). Under .claude/audits/, so the tree fingerprint ignores it.
    A path-containment proof must persist before L5.6 records. Other proof receipts are best effort.
    """
    contained, _ = _contained_reds(results)
    try:
        from cca_checks import deferred, pipeline_state
        state = pipeline_state.load(".")
        if state is None:
            return
        path = deferred.runs_dir(".") / state.run_id / "L5.6.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [_saved_proof(r) for r in results]
        # A REVISE cycle may re-run only some proofs: keep the earlier verdicts of the rest.
        rerun = {r.finding for r in results}
        try:
            earlier = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        except ValueError:
            earlier = []
        if isinstance(earlier, list):
            rows = [e for e in earlier
                    if isinstance(e, dict) and e.get("finding") not in rerun] + rows
        if contained:
            pipeline_state._store_run_file(state, "L5.6.json", rows, ".")
        else:
            path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 (see the docstring)
        if contained:
            raise ValueError(f"could not persist the path-containment proof: {exc}") from exc
        print(f"warning: could not save the L5.6 proof file ({exc})", file=sys.stderr)


def _lite_unproven(results: list[ProofResult]) -> list[str]:
    """The findings a LITE run planned to fix that no RED proof covers, by finding or fix id.

    A LITE run has no architect to find an orphan fix, so this tool refuses one: every finding
    in L3's `to_fix`, P2 included, needs a RED proof. Empty on every other tier.
    """
    try:
        from cca_checks import layer_outputs, pipeline_state
    except ImportError:
        return []  # _record reports the missing package
    state = pipeline_state.load(".")
    if state is None or state.tier != "LITE":
        return []
    plan = pipeline_state._stored_json(state, "L3", ".")
    planned = plan.get("to_fix", []) if isinstance(plan, dict) else []
    stored = pipeline_state._stored_json(state, "L4", ".")
    fixes = layer_outputs.l4_fixes(stored) if stored is not None else []
    proved = {r.finding.upper() for r in results if r.verdict == RED}
    covered = proved | {str(f["finding"]).upper() for f in fixes
                        if str(f.get("fix_id")).upper() in proved}
    return [finding for finding in planned if str(finding).upper() not in covered]


def _code_unproven(results: list[ProofResult],
                   parked: list[str]) -> tuple[list[str], list[str]]:
    """The fixes of a STANDARD or DEEP run that change code and that no proof in `results` names,
    and the `parked` fixes as L5.6 names them for the architect.

    A finding's priority says how bad the defect was, not whether its fix can break something:
    in a DEEP run of 2026-12-14 every finding was P3, so no fix owed a proof, and a fix that
    rewrote a string clip reached the architect untested and wrong. So every fix still in the
    tree that changes more than comments, docstrings or prose (`fixaudit.code_fixes`) needs one,
    whatever its priority. A fix that cannot fail before it lands, a refactor meant to change no
    behaviour, is parked. A claimed proof that is not RED is left to `_l5_6_entry`, which
    records L5.6 failed.

    A parked fix stays in L4, so in a file a live fix also changed it still looks unproven. It is
    excused only when every code file it lists that changed belongs to a fix proved RED, so no
    changed file goes unproved; whose hunks a shared file holds is the architect's to check.
    Raises ValueError when the run's fixes cannot be read or a parked fix is not excused.
    """
    try:
        from cca_checks import fixaudit, pipeline_state
    except ImportError:
        return [], []  # _record reports the missing package
    state = pipeline_state.load(".")
    if state is None or state.tier not in ("STANDARD", "DEEP"):
        if parked:
            raise ValueError("--parked-fix needs an open STANDARD or DEEP run")
        return [], []
    tree = pipeline_state.current_tree(state, ".")
    if tree is None:
        raise ValueError("the working tree could not be fingerprinted, so the fixes that change "
                         "code cannot be found")
    if not parked and (tree == state.prefix_tree or "L4" not in state.layers):
        return [], []
    listed = {str(f["fix_id"]).upper(): f for f in fixaudit.stored_fixes(Path("."), state)}
    claimed = {r.finding.upper() for r in results}
    held = {fix_id.upper() for fix_id in parked}
    for fix_id in sorted(held):
        if fix_id not in listed:
            raise ValueError(f"--parked-fix: L4 lists no fix {fix_id}")
        if fix_id in claimed:
            raise ValueError(f"--parked-fix: {fix_id} is both parked and proved")
    fixes = fixaudit.code_fixes(Path("."), state, tree)
    live = [f for f in fixes if str(f["fix_id"]).upper() not in held]

    def named(fix: dict, ids: set[str]) -> bool:
        return bool({str(fix["fix_id"]).upper(), str(fix["finding"]).upper()} & ids)

    red = {r.finding.upper() for r in results if r.verdict == RED}
    proved = {path for f in live if named(f, red) for path in f["code_files"]}
    for f in fixes:
        left = sorted(set(f["code_files"]) - proved)
        if str(f["fix_id"]).upper() in held and left:
            raise ValueError(f"--parked-fix: {f['fix_id']} is still in the tree "
                             f"({', '.join(left)}), and no fix proved RED lists that change; "
                             "revert it whole")
    return ([f["fix_id"] for f in live if not named(f, claimed)],
            [f"{listed[i]['fix_id']} ({listed[i]['finding']})" for i in sorted(held)])


def _record(status: str, detail: str, results: list[ProofResult],
            parked: list[str] | None = None) -> int:
    """Record L5.6, refusing while a fix that changes code has no proof in `results` and is not
    in `parked`, the ids of the fixes declared reverted.

    Every recorder of L5.6 (this tool and `cca_checks.qwen_tests`) comes through here.
    """
    try:
        from cca_checks import pipeline_state
    except ImportError:
        print("cannot record L5.6: cca_checks is not importable here", file=sys.stderr)
        return 3
    try:
        contained, tree = _contained_reds(results)
        if contained:
            _require_saved_containment(contained)
        code, excused = _code_unproven(results, parked or [])
    except ValueError as exc:
        print(f"cannot record L5.6: {exc}", file=sys.stderr)
        return 2
    if code:
        print(f"cannot record L5.6: {', '.join(code)} change code and no proof names "
              "them; every fix that changes code needs one whatever its priority (verify "
              "--proof FIX-ID=NODEID --record), and a fix that cannot fail before it lands is "
              "parked: revert it whole and pass --parked-fix FIX-ID", file=sys.stderr)
        return 2
    if excused:
        detail += f"; parked without a proof: {', '.join(excused)}"
    try:
        if contained:
            pipeline_state.record("L5.6", status=status, detail=detail, source="tool", tree=tree)
        else:
            pipeline_state.record("L5.6", status=status, detail=detail, source="tool")
    except ValueError as exc:
        print(f"cannot record L5.6: {exc}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the tool; `argv` defaults to `sys.argv[1:]`, as a standalone script reads it.

    `python -m cca_checks scorecard|tautology ...` passes its remaining arguments here,
    so the pipeline runs the copy inside the installed package, never a stale one in a
    project's `.claude/tools/`.
    """
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("snapshot", help="save pre-fix content (run at Layer 4 start)")
    s.add_argument("files", nargs="+", type=Path)
    s.add_argument("--snapdir", type=Path, default=DEFAULT_SNAPDIR)

    v = sub.add_parser("verify", help="prove each claimed red->green test was really red")
    v.add_argument("--proof", action="append", default=[],
                   metavar="FINDING=NODEID[@SNAPDIR]",
                   help="repeatable, e.g. --proof FIX-004=tests/test_x.py::test_injection; "
                        "@SNAPDIR judges that proof against its own snapshot (a fix audit "
                        "pass's) instead of --snapdir. The text after the LAST @ is read as "
                        "SNAPDIR only when it names an existing directory holding a snapshot "
                        "manifest; otherwise the whole text is the node id")
    for name, what in (("route", "the route the refusal test requests, as the test writes it "
                                 "(a path such as /orders/ or a route name)"),
                       ("intruder", "the user the refusal test signs in as, who must be "
                                    "refused, as the test names it"),
                       ("owner", "the user who owns the resource, as the control test names "
                                 "it"),
                       ("control", "the node id of the test where the owner makes the same "
                                   "request and succeeds")):
        v.add_argument(f"--{name}", action="append", default=[], metavar="FINDING=VALUE",
                       help=f"repeatable; required for the proof of an access-control fix: "
                            f"{what}")
    v.add_argument("--containment-control", action="append", default=[], metavar="FINDING=NODEID",
                   help="repeatable; separate passing control for a recorded path-containment fix")
    v.add_argument("--snapdir", type=Path, default=DEFAULT_SNAPDIR)
    v.add_argument("--json", action="store_true")
    v.add_argument("--record", action="store_true",
                   help="record L5.6 in the open CCA run")
    v.add_argument("--no-proofs", action="store_true",
                   help="no fix changes code, no CONFIRMED P1 and no fix audit repair needs a "
                        "proof; records L5.6 with zero proofs")
    v.add_argument("--parked", type=int, default=0, metavar="N",
                   help="with --no-proofs: N CONFIRMED P1 findings were parked (edit "
                        "reverted, UNCERTAIN to a human), so they need no proof")
    v.add_argument("--parked-fix", action="append", default=[], metavar="FIX-ID",
                   help="repeatable, with --proof: this fix was parked and reverted, so it has "
                        "no proof; refused while a code file it lists changed and no fix "
                        "proved RED lists that file")

    a = ap.parse_args(argv)
    if a.cmd == "snapshot":
        return cmd_snapshot(a.files, a.snapdir)

    if a.no_proofs:
        if a.containment_control:
            raise SystemExit("--containment-control needs a corresponding --proof")
        if a.proof:
            raise SystemExit("--no-proofs and --proof are mutually exclusive")
        if a.parked_fix:
            raise SystemExit("--parked-fix goes with --proof; with --no-proofs use --parked N")
        if not a.record:
            return 0
        try:
            planned = _planned_p1()
            owed = _owed_fix_audit_proofs()
        except ValueError as exc:
            print(f"cannot record L5.6: {exc}", file=sys.stderr)
            return 2
        unproven = _lite_unproven([])
        if unproven:
            print(f"cannot record L5.6 with zero proofs: this LITE run planned to fix "
                  f"{', '.join(unproven)}, and on LITE every fix needs a RED proof "
                  "(verify --proof FIX-ID=NODEID --record)", file=sys.stderr)
            return 2
        if owed:
            print(f"cannot record L5.6 with zero proofs: the fix audit repairs of "
                  f"{', '.join(owed)} each need a RED proof against their pass snapshot "
                  "(verify --proof FA-<k>-<n>=NODEID@.claude/audits/.fixaudit_snapshot/"
                  "pass-<k> --record)", file=sys.stderr)
            return 2
        if a.parked < 0 or a.parked > planned:
            print(f"cannot record L5.6: --parked {a.parked} is not a count of parked P1s; "
                  f"the ledger holds {planned} CONFIRMED P1 finding(s) for this run",
                  file=sys.stderr)
            return 2
        if planned > a.parked:
            print(f"cannot record L5.6 with zero proofs: the disposition ledger holds "
                  f"{planned} CONFIRMED P1 finding(s) for this run and fixes landed, and "
                  f"{a.parked} were declared parked; each fixed P1 needs a RED proof "
                  "(verify --proof FIX-ID=NODEID --record)", file=sys.stderr)
            return 2
        if a.parked:
            return _record("done", f"0 proofs claimed; {a.parked} CONFIRMED P1 parked", [])
        return _record("done", "0 proofs claimed (no P1 to prove)", [])

    proofs = []
    for spec in a.proof:
        if "=" not in spec:
            raise SystemExit(f"--proof needs FINDING=NODEID, got {spec!r}")
        f, n = spec.split("=", 1)
        # A node id may hold an @ (a parametrize id), so only a real snapshot splits it off.
        node, _, where = n.rpartition("@")
        if node and where and (Path(where) / MANIFEST).is_file():
            proofs.append((f, node, Path(where)))
        else:
            proofs.append((f, n))
    if not proofs:
        raise SystemExit("verify needs at least one --proof FINDING=NODEID")
    if a.parked:
        raise SystemExit("--parked N goes with --no-proofs; with --proof use --parked-fix FIX-ID")
    decls: dict[str, dict[str, str]] = {}
    for name in ACCESS_FIELDS:
        for spec in getattr(a, name):
            if "=" not in spec:
                raise SystemExit(f"--{name} needs FINDING=VALUE, got {spec!r}")
            key, value = spec.split("=", 1)
            decls.setdefault(key.strip().upper(), {})[name] = value
    try:
        keys = _access_control_keys()
    except ValueError as exc:
        raise SystemExit(f"cannot tell which proofs answer an access-control finding: {exc}"
                         ) from None

    try:
        containment_ids = _class_proof_aliases("path-containment")
        controls = _containment_controls(a.containment_control, proofs, containment_ids,
                                         keys, decls)
        tree = _containment_tree() if controls else ""
        results = (verify(proofs, a.snapdir, controls=controls) if controls
                   else verify(proofs, a.snapdir))
        _judge_containment(results, set(containment_ids), tree)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    results = judge_access(results, decls, keys, a.snapdir)
    if a.json:
        print(json.dumps([_result_json(r) for r in results], indent=2))
    else:
        print(render(results))
    # Non-zero if any claimed proof is not a proof — this is a gate.
    exit_code = 1 if any(r.verdict != RED for r in results) else 0
    if a.record:
        try:
            _save_proofs(results)
        except ValueError as exc:
            print(f"cannot record L5.6: {exc}", file=sys.stderr)
            return 2
        unproven = _lite_unproven(results)
        if unproven:
            print(f"cannot record L5.6: this LITE run planned to fix {', '.join(unproven)}, "
                  "and no RED proof covers it; on LITE every fix needs one", file=sys.stderr)
            return 2
        status, detail = _l5_6_entry(results)
        recorded = _record(status, detail, results, a.parked_fix)
        if recorded:
            return recorded
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
