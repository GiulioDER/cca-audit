"""The state of the shell the commit guard walks, and what a word expands to in it.

Loaded by path from beside `cca_pipeline_guard.py`; the standard library only.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import time

_HERE = pathlib.Path(__file__).resolve().parent


def _load_part(name: str):
    """The guard's file `name` from beside this one, loaded once per directory."""
    key = str(_HERE / name)
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, _HERE / f"{name}.py")
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[key] = module
    return sys.modules[key]


_words = _load_part("cca_guard_words")
_UNKNOWN = _words._UNKNOWN
_Word = _words._Word
_bash = _load_part("cca_guard_bash")
_brace_expands = _bash._brace_expands
_paths = _load_part("cca_guard_paths")
_Field = _paths._Field
_join = _paths._join
_pathnames = _paths._pathnames
_ps_wildcard = _paths._ps_wildcard
_Unknowable = _paths._Unknowable

#: Seconds the walk may take before the command counts as too complex to model. It is
#: checked between commands, so one command's cost is bounded by `_MAX_EXPANDED` instead.
#: Both keep the guard inside the 60 s hook timeout, which fails open, with room for the
#: 30 s fingerprint.
_DEADLINE_S = 15
_MAX_VALUE = 1_000_000  # characters a variable may hold before its value counts as unknown
#: Characters the walk may expand in all before the command counts as too complex to
#: model: about a second of path and name work, so `cd $X$X...` cannot outrun the hook.
_MAX_EXPANDED = 20_000_000
_MAX_GLOB_ENTRIES = 4096  # directory entries one command's expansions may read
_MISSING = object()


class _Shell:
    """The variables and options of the walked shell; `_Walk` adds the commands.

    A value the walk cannot know is None, and a word that needs one expands to an unknown
    field rather than to a guess.
    """

    def __init__(self):
        self.vars: dict[str, str | None] = {}
        self.funcs: dict[str, tuple] = {}  # name: (body, defined only on some paths)
        self.cond = 0         # > 0 while walking code that may or may not run
        self.ifs_changed = False      # IFS assigned: unquoted expansions split unknowably
        self.globs_changed = False    # `set -f` or a glob `shopt`: patterns expand unknowably
        self.glob_budget = [_MAX_GLOB_ENTRIES]
        self.deadline = time.monotonic() + _DEADLINE_S
        self.expanded = 0  # characters `_fields` has read or built, bounded by _MAX_EXPANDED
        self.untrusted: set[str] = set()  # names some mention may write unseen (_untrusted_names)
        self.opaque = False  # a nameref was declared: any assignment may write another name

    def _scoped(self, run):
        """Run `run()` as a subshell does: nothing it assigns or defines comes back."""
        saved = dict(self.vars), dict(self.funcs), self.ifs_changed, self.globs_changed
        try:
            return run()
        finally:
            self.vars, self.funcs, self.ifs_changed, self.globs_changed = saved

    def _maybe(self, run):
        """Run `run()` as code that may not run at all (a branch, `&&`, a loop body)."""
        self.cond += 1
        try:
            return run()
        finally:
            self.cond -= 1

    def _set(self, name: str, value: str | None) -> None:
        if value is not None and len(value) > _MAX_VALUE:
            value = None  # `X=$X$X` repeated would make every later step slower
        if self.cond and self.vars.get(name, _MISSING) != value:
            value = None  # one path assigns it, another may not: unknown
        if name in ("PWD", "OLDPWD"):
            value = None  # bash rewrites both on every `cd`, so an assigned value goes stale
        self.vars[name] = value

    def _forget(self, permanent: bool = False) -> None:
        """Code the walk cannot see ran in this shell: every variable may have changed."""
        self.vars = dict.fromkeys(self.vars)
        self.opaque = self.opaque or permanent
        self.globs_changed = True  # and any glob option (STAKES-003)

    # -- expansion -------------------------------------------------------------------

    def _value(self, name: str, state: tuple) -> str | None:
        """A variable's value, or None when this hook cannot know it.

        Only what the command itself assigns is known, plus PWD, OLDPWD and HOME. The
        hook's own environment is not the shell's (Claude Code gives hooks variables, such
        as CLAUDE_PROJECT_DIR, that the Bash tool's shell does not have, and the other way
        round), so reading it would turn an unknown directory into a wrong known one.
        """
        if self.opaque or name in self.untrusted:
            return None  # written somewhere the walk does not model: not even its default
        if name in self.vars:
            return self.vars[name]
        if name == "PWD":
            return None if state[0] is None else str(state[0])
        if name == "OLDPWD":
            return None if state[1] is None else str(state[1])
        if name == "HOME":
            return os.environ.get("HOME") or os.path.expanduser("~")
        return None

    def _fields(self, word: _Word, state: tuple, split: bool = True) -> list[tuple[str, bool]]:
        """The fields `word` expands to, each `(text, unknown)`.

        With `split` (bash words), a field holding an unquoted `*`, `?` or `[` is a
        `_Field` that keeps which of its characters were quoted, for `_expand`.
        """
        fields: list[tuple[str, bool]] = []
        text: list[str] = []
        chunks: list[tuple[str, bool]] = []  # (text, unquoted) of the field so far
        unknown = False
        started = False

        def flush():
            nonlocal text, chunks, unknown, started
            if started:
                self.expanded += sum(map(len, text))
                if self.expanded > _MAX_EXPANDED:
                    raise RuntimeError("command too complex to model")
                field = ("".join(text), unknown)
                if split and not unknown and any(
                        active and any(c in chunk for c in "*?[") for chunk, active in chunks):
                    field = _Field(field)
                    field.pattern = tuple(chunks)
                fields.append(field)
            text, chunks, unknown, started = [], [], False, False

        for part in word.parts:
            kind = part[0]
            if kind == "lit":
                text.append(part[1])
                chunks.append((part[1], not part[2]))
                started = True
                continue
            if kind == "tilde":
                value = os.path.expanduser("~" + part[1]) if part[1] else self._value("HOME", state)
            else:
                value = self._value(part[1], state) if kind == "var" else None
            if value is None or (kind == "tilde" and value.startswith("~")):
                text.append(_UNKNOWN)
                unknown = started = True
                continue
            if not split or kind == "tilde" or part[-1]:
                text.append(value)
                chunks.append((value, False))  # quoted, or a tilde, which POSIX never globs
                started = True
                continue
            if self.ifs_changed or self.opaque or "IFS" in self.untrusted:
                # split on an IFS this walk does not track, or one written where it cannot see
                text.append(_UNKNOWN)
                unknown = started = True
                continue
            # Charged before the split, which reads the whole value: a flush comes too late
            # to bound it.
            self.expanded += len(value)
            if self.expanded > _MAX_EXPANDED:
                raise RuntimeError("command too complex to model")
            pieces = value.split()
            if value[:1].isspace():
                flush()
            for n, piece in enumerate(pieces):
                if n:
                    flush()
                text.append(piece)
                chunks.append((piece, True))  # an unquoted expansion is globbed too
                started = True
            if pieces and value[-1:].isspace():
                flush()
        flush()
        if _brace_expands(word.raw):
            fields = [(t, True) for t, _ in fields]
        return fields

    def _home(self, state: tuple) -> pathlib.Path | None:
        home = self._value("HOME", state)
        return None if home is None else _join(state[0], (home, False))

    def _expand(self, field: tuple, base: pathlib.Path | None, ps: bool = False) -> tuple:
        """`field` after pathname expansion in `base`, as one field.

        Called only where a directory or the program is decided. No match leaves the
        word as typed, as bash does without nullglob. A pattern this hook cannot expand,
        or one naming several paths, is unknown: the shell would pass several words, which
        `cd`, `git -C` and Set-Location each refuse or read as the next argument, and that
        is not modelled. `ps` reads the text with PowerShell's wildcard rules. The field
        itself comes back when nothing was expanded.
        """
        if field[1]:
            return field
        if ps:
            pattern = _ps_wildcard(field[0])
        else:
            pattern = [(c, active) for chunk, active in getattr(field, "pattern", ())
                       for c in chunk]
        if not any(active and c in "*?[" for c, active in pattern):
            return field
        try:
            # GLOBIGNORE removes matches and turns on dotglob (SEC-002), and code the walk
            # cannot see may have set any glob option (STAKES-003).
            if not ps and (self.globs_changed or self.opaque or "GLOBIGNORE" in self.vars
                           or "GLOBIGNORE" in self.untrusted):
                raise _Unknowable("glob options this walk does not track")
            paths = _pathnames(pattern, base, ps, self.glob_budget)
        except _Unknowable:
            return (_UNKNOWN, True)
        if not paths:
            return field
        return (paths[0], False) if len(paths) == 1 else (_UNKNOWN, True)

    # -- assignments ------------------------------------------------------------------

    def _per_state(self, states: set, run_one) -> set:
        """`run_one(state)` for each state, each from the variables before the command.

        Variables are one dict, not part of a state, so a command walked once per state
        would otherwise apply its assignments once per state (`X+=a` appended twice). The
        runs are merged afterwards: a name the states leave different becomes unknown.
        """
        listed = list(states)
        if len(listed) == 1:
            return run_one(listed[0])
        before = dict(self.vars)
        out: set = set()
        results = []
        for state in listed:
            if time.monotonic() > self.deadline:
                raise RuntimeError("command too complex to model")
            self.vars = dict(before)
            out |= run_one(state)
            results.append(self.vars)
        merged = dict(before)
        for key in set().union(*results):
            values = {result.get(key, _MISSING) for result in results}
            value = values.pop() if len(values) == 1 else None
            if value is _MISSING:
                merged.pop(key, None)
            else:
                merged[key] = value
        self.vars = merged
        return out

    def _assignment(self, word: _Word, state: tuple) -> tuple[str, str | None]:
        head = word.parts[0][1]
        name, _, rest = head.partition("=")
        value = _Word()
        if rest:
            value.lit(rest, False)
        value.parts.extend(word.parts[1:])
        fields = self._fields(value, state, split=False)
        text = fields[0] if fields else ("", False)
        known = None if text[1] else text[0]
        key = name.rstrip("+").split("[")[0]
        if name.endswith("+"):  # `X+=v` appends
            old = self._value(key, state)
            known = None if old is None or known is None else old + known
        return key, known
