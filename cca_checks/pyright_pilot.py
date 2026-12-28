"""Compare Pyright diagnostics on the two trees that CCA actually judges."""

from __future__ import annotations

import io
import json
import ntpath
import os
import subprocess
import sys
import tempfile
import tokenize
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path, PurePosixPath
from unicodedata import normalize
from uuid import uuid4

from . import pipeline_state as ps
from .config import TIMEOUT_S
from .fixaudit import _HUNK
from .pyright_check import RULES_BY_CLAIM, _has_pyright_directive, _line_bounds, parse_result
from .toolpath import is_windows_batch_launcher, resolve_tool

_CLAIM_BY_RULE = {rule: claim for claim, rules in RULES_BY_CLAIM.items() for rule in rules}
_ENVIRONMENT_RULES = {"reportMissingImports", "reportMissingModuleSource", "reportMissingTypeStubs"}
_MAX_ENTRY_POINTS = 32
_MAX_BLOBS = 3_000
_MAX_BYTES = 32 * 1024 * 1024
_ANCHOR_PREVIEW_CHARS = 200
_PROFILE = "cca-pyright-standard-v1"
_WINDOWS_DEVICES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"{kind}{digit}" for kind in ("COM", "LPT") for digit in "123456789\u00b9\u00b2\u00b3"),
}


class PilotUnavailable(ValueError):
    pass


def _git_output(root: Path, *args: str) -> bytes:
    done = ps._git(root, *args)
    if done is None or done.returncode:
        raise PilotUnavailable(f"git {args[0]} could not read the comparison trees")
    return done.stdout


def _python_file(path: str) -> bool:
    return path.lower().endswith((".py", ".pyi")) and not path.startswith(".claude/audits/")


def _changed_paths(root: Path, before: str, after: str) -> dict[str, str]:
    output = _git_output(root, "diff", "--no-ext-diff", "--name-status", "-z",
                         "--find-renames", "-l200", before, after, "--")
    entries = iter(output.decode("utf-8").split("\0")[:-1])
    changed = {}
    for status in entries:
        old = next(entries)
        new = next(entries) if status.startswith(("R", "C")) else old
        if status != "D" and _python_file(new):
            changed[new] = old
    return changed


def _windows_reserved_component(name: str) -> bool:
    isreserved = getattr(ntpath, "isreserved", None)
    if isreserved is not None:
        return isreserved(name)
    return (
        name.endswith((" ", "."))
        or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
        or name.partition(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES
    )


def _materialize(root: Path, tree: str, target: Path) -> set[str]:
    raw = _git_output(root, "ls-tree", "-r", "-l", "-z", "--full-tree", tree)
    files = {}
    skipped = set()
    for entry in raw.decode("utf-8").split("\0")[:-1]:
        header, name = entry.split("\t", 1)
        if not _python_file(name):
            continue
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
            raise PilotUnavailable("a Python path cannot be represented in the analysis snapshot")
        if sys.platform == "win32" and any(
            _windows_reserved_component(part) for part in path.parts
        ):
            raise PilotUnavailable("a Python path contains a reserved Windows component")
        mode, _, oid, size = header.split()
        if mode not in {"100644", "100755"}:
            skipped.add(name)
            continue
        files[name] = (oid, int(size))
    if len(files) > _MAX_BLOBS or sum(size for _, size in files.values()) > _MAX_BYTES:
        raise PilotUnavailable("the Python source snapshot exceeds the pilot budget")
    if not files:
        return skipped
    git = ps.core._git_exe(str(root))
    if git is None:
        raise PilotUnavailable("trusted git unavailable")
    data = b"".join(oid.encode("ascii") + b"\n" for oid, _ in files.values())
    done = subprocess.run([git, "-C", str(root), "cat-file", "--batch"], input=data,
                          capture_output=True, timeout=ps.core.FINGERPRINT_TIMEOUT_S, check=True)
    stream = io.BytesIO(done.stdout)
    seen = set()
    collision = "Python snapshot paths collide on this filesystem"
    for name, (oid, size) in files.items():
        path = target / name
        key = os.path.normcase(str(path))
        if key in seen:
            raise PilotUnavailable(collision)
        seen.add(key)
        if stream.readline() != f"{oid} blob {size}\n".encode("ascii"):
            raise PilotUnavailable("git returned an incomplete Python source snapshot")
        content = stream.read(size)
        if len(content) != size or stream.read(1) != b"\n":
            raise PilotUnavailable("git returned an incomplete Python source blob")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            snapshot = path.open("xb")
        except FileExistsError as exc:
            raise PilotUnavailable(collision) from exc
        with snapshot:
            snapshot.write(content)
    return skipped


def _scan(exe: str, root: Path, paths: list[str], skipped: set[str]) -> dict:
    entry_points = [name for name in paths if (root / name).is_file()]
    gaps = {name: "non-regular Python path" for name in sorted(skipped)}
    if not entry_points:
        return {"files": [], "version": None, "diagnostics": [], "gaps": gaps}
    config = root / "pyrightconfig.json"
    config.write_text(json.dumps({"typeCheckingMode": "standard", "enableTypeIgnoreComments": False,
                                  "extraPaths": [".", "src"]}), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    command = [exe, "--project", str(config), "--outputjson", "--pythonpath", sys.executable,
               *(str(root / name) for name in entry_points)]
    if os.name == "nt" and len(subprocess.list2cmdline(command)) >= 8_000:
        raise PilotUnavailable("literal Python paths exceed the Windows command line budget")
    done = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", timeout=min(30, TIMEOUT_S), check=False)
    result = parse_result(done, expected_files=len(entry_points))
    if result is None:
        raise PilotUnavailable(
            f"Pyright returned incomplete or invalid output (exit {done.returncode})"
        )
    names = {os.path.normcase(str(root / name)): name for name in entry_points}
    sources = {}
    for name in entry_points:
        path = root / name
        if _has_pyright_directive(str(path)):
            gaps[name] = "inline Pyright directive or unreadable token stream"
        with tokenize.open(path) as source:
            sources[name] = [line.removesuffix("\n") for line in source]
    diagnostics = []
    anchors: dict[tuple[str, int, int], tuple[str, str]] = {}
    for raw in result.diagnostics:
        name = names.get(os.path.normcase(os.path.normpath(raw["file"])))
        if name is None:
            raise PilotUnavailable("Pyright emitted diagnostics outside the requested entry points")
        rule = raw.get("rule")
        if rule is None or rule in _ENVIRONMENT_RULES:
            gaps.setdefault(name, f"Pyright reported {rule or 'an unclassified diagnostic'}")
        if raw["severity"] != "error" or rule not in _CLAIM_BY_RULE:
            continue
        bounds = _line_bounds(raw)
        if bounds is None or bounds[1] > len(sources[name]):
            raise PilotUnavailable("Pyright emitted an out-of-file diagnostic range")
        first_line, last_line = bounds
        span_key = (name, first_line, last_line)
        if span_key not in anchors:
            span = "\n".join(sources[name][first_line - 1:last_line])
            anchors[span_key] = (span[:_ANCHOR_PREVIEW_CHARS],
                                 sha256(span.encode("utf-8", errors="surrogatepass")).hexdigest())
            del span
        preview, digest = anchors[span_key]
        diagnostics.append({"file": name, "line": first_line,
                            "column": raw["range"]["start"]["character"] + 1, "end_line": last_line,
                            "rule": rule, "claim_type": _CLAIM_BY_RULE[rule],
                            "message": raw["message"].replace(str(root), "<snapshot>"),
                            "anchor": preview, "anchor_sha256": digest})
    return {"files": entry_points, "version": result.version, "diagnostics": diagnostics,
            "gaps": gaps}


def _line_changes(root: Path, old_file: Path, new_file: Path,
                  scratch: Path) -> list[tuple[int, int, int]]:
    """For each hunk, return its new end (exclusive), new start and offset to the old tail."""
    old_diff, new_diff = scratch / "diff-before", scratch / "diff-after"
    for snapshot, diff_input in ((old_file, old_diff), (new_file, new_diff)):
        content = snapshot.read_bytes()
        diff_input.write_bytes(content.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
    done = ps._git(root, "-c", "core.autocrlf=false", "diff", "--no-index",
                   "--no-ext-diff", "--no-textconv", "--no-color", "--text",
                   "--unified=0", "--inter-hunk-context=0", "--diff-algorithm=histogram",
                   "--", str(old_diff), str(new_diff))
    if done is None or done.returncode not in (0, 1) or done.stderr:
        raise PilotUnavailable("git could not compare Python source lines")
    changes = []
    for line in io.BytesIO(done.stdout):
        if not line.startswith(b"@@ "):
            continue
        match = _HUNK.match(line.decode("ascii", errors="ignore"))
        if match is None:
            raise PilotUnavailable("git returned an invalid diagnostic comparison hunk")
        old_first, old_count, new_first, new_count = match.groups()
        old_len, new_len = int(old_count or 1), int(new_count or 1)
        # Git counts an empty side from the line before the hunk.
        old_end = int(old_first) + old_len + (old_len == 0)
        new_start = int(new_first) + (new_len == 0)
        new_end = new_start + new_len
        changes.append((new_end, new_start, old_end - new_end))
    return changes


def _key(diagnostic: dict, file: str, offset: int = 0) -> tuple:
    return (file, diagnostic["line"] + offset, diagnostic["end_line"] + offset,
            diagnostic["rule"], diagnostic["message"], diagnostic["anchor_sha256"],
            diagnostic["column"])


def _selection_key(name: str) -> str:
    return normalize("NFD", normalize("NFD", name).casefold())


def _selected_paths(root: Path, changed: dict[str, str], selected: list[str] | None) -> list[str]:
    if selected is None:
        return sorted(changed)
    scope = set(changed).intersection(selected)
    aliases = set(selected) - scope
    if not aliases:
        return sorted(scope)
    candidates: dict[str, list[str]] = {}
    for name in changed:
        candidates.setdefault(_selection_key(name), []).append(name)
    for alias in sorted(aliases):
        matches = []
        for name in candidates.get(_selection_key(alias), []):
            try:
                same_file = (root / alias).samefile(root / name)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if same_file:
                matches.append(name)
        if len(matches) > 1:
            raise PilotUnavailable("a selected Python path matches multiple changed paths")
        scope.update(matches)
    return sorted(scope)


def _compare(root: Path, before: str, after: str, selected: list[str] | None) -> dict:
    top = Path(os.fsdecode(_git_output(root, "rev-parse", "--show-toplevel").rstrip())).resolve()
    if root != top:
        raise PilotUnavailable("run the Pyright pilot at the Git root")
    changed = _changed_paths(root, before, after)
    scope = _selected_paths(root, changed, selected)
    if not scope:
        return {"status": "skipped", "reason": "no changed Python entry points in scope"}
    if len(scope) > _MAX_ENTRY_POINTS:
        raise PilotUnavailable("the changed Python entry points exceed the pilot budget")
    exe = resolve_tool("pyright", str(root))
    if exe is None:
        raise PilotUnavailable("trusted Pyright unavailable")
    if is_windows_batch_launcher(exe):
        raise PilotUnavailable("Windows Pyright batch launchers cannot receive literal paths")
    with tempfile.TemporaryDirectory(prefix="cca-pyright-") as temp:
        scratch = Path(temp)
        old_root, new_root = scratch / "before", scratch / "after"
        old_root.mkdir()
        new_root.mkdir()
        old_skipped = _materialize(root, before, old_root)
        new_skipped = _materialize(root, after, new_root)
        old = _scan(exe, old_root, sorted({changed[name] for name in scope}), old_skipped)
        new = _scan(exe, new_root, scope, new_skipped)
        versions = {old["version"], new["version"]} - {None}
        if len(versions) > 1:
            raise PilotUnavailable("Pyright version changed between snapshots")
        old_files = {d["file"] for d in old["diagnostics"]}
        line_changes = {
            name: _line_changes(root, old_root / changed[name], new_root / name, scratch)
            for name in sorted({d["file"] for d in new["diagnostics"]})
            if changed[name] in old_files
        }
    existing = Counter(_key(d, d["file"]) for d in old["diagnostics"])
    added = []
    for diagnostic in new["diagnostics"]:
        name = diagnostic["file"]
        hunks = line_changes.get(name)
        if hunks is None:
            added.append(diagnostic)
            continue
        following = bisect_right(hunks, diagnostic["line"], key=lambda hunk: hunk[0])
        if following < len(hunks) and hunks[following][1] <= diagnostic["end_line"]:
            added.append(diagnostic)
            continue
        offset = hunks[following - 1][2] if following else 0
        key = _key(diagnostic, changed[name], offset)
        if existing[key]:
            existing[key] -= 1
        else:
            added.append(diagnostic)
    partial = bool(old["gaps"] or new["gaps"] or set(scope) != set(new["files"]))
    return {"status": "partial" if partial else "complete", "files": scope,
            "version": new["version"] or old["version"], "baseline": old, "examined": new,
            "new_diagnostics": added}


def record(state: ps.PipelineState, root: str | Path, phase: str, before: str | None,
           after: str | None, selected: list[str] | None = None) -> dict:
    receipt = {"schema": 1, "run_id": state.run_id, "phase": phase, "mode": "advisory",
               "baseline_treeish": before, "examined_tree": after, "profile": _PROFILE,
               "python": sys.version.split()[0], "platform": sys.platform}
    try:
        if before is None or after is None:
            raise PilotUnavailable("one of the comparison trees is unavailable")
        receipt.update(_compare(Path(root).resolve(), before, after, selected))
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as exc:
        receipt.update(status="unavailable", reason=str(exc))
    suffix = f"-{uuid4().hex}" if phase == "l5" else ""
    name = f"pyright-{phase}{suffix}.json"
    summary = {"status": receipt["status"], "receipt": f".claude/audits/runs/{state.run_id}/{name}"}
    if "new_diagnostics" in receipt:
        summary["new_diagnostics"] = len(receipt["new_diagnostics"])
    if "reason" in receipt:
        summary["reason"] = receipt["reason"]
    try:
        ps._store_run_file(state, name, receipt, root)
    except ps.RecordRefused as exc:
        return {"status": "unavailable", "reason": str(exc)}
    return summary
