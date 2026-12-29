"""The walk over a parsed command: the directories a `git commit` in it would run in.

Loaded by path from beside `cca_pipeline_guard.py`; the standard library only.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import re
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
_MAX_NESTING = _words._MAX_NESTING
_UNKNOWN = _words._UNKNOWN
_Unparsed = _words._Unparsed
_Word = _words._Word
_bash = _load_part("cca_guard_bash")
_ArithIsCommand = _bash._ArithIsCommand
_Bash = _bash._Bash
_BASHISMS = _bash._BASHISMS
_DECLARATIONS = _bash._DECLARATIONS
_NAME = _bash._NAME
_untrusted_names = _bash._untrusted_names
_powershell = _load_part("cca_guard_powershell")
_PS_ASSIGN_OPS = _powershell._PS_ASSIGN_OPS
_Pwsh = _powershell._Pwsh
_split_ps_operator = _powershell._split_ps_operator
_paths = _load_part("cca_guard_paths")
_changes_globs = _paths._changes_globs
_join = _paths._join
_programs = _load_part("cca_guard_programs")
_env_directory = _programs._env_directory
_envs_before = _programs._envs_before
_git_commit = _programs._git_commit
_POSIX_SHELLS = _programs._POSIX_SHELLS
_program = _programs._program
_pwsh_script = _programs._pwsh_script
_shell_script = _programs._shell_script
_shell = _load_part("cca_guard_shell")
_MISSING = _shell._MISSING
_Shell = _shell._Shell


class _Maybe:
    """Text that may run a commit the walk cannot see, and the directory it starts in.

    `start` is where the shell was when it reached that text (None when the walk cannot
    know), so it is judged from there and not from the session's own directory.
    """

    __slots__ = ("start",)

    def __init__(self, start: pathlib.Path | None = None):
        self.start = start

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Maybe) and self.start == other.start

    def __hash__(self) -> int:
        return hash(("MAYBE", self.start))

    def __repr__(self) -> str:
        return f"MAYBE({self.start})"


_MAX_STEPS = 50_000   # commands walked before the command counts as too complex to model
_MAX_STATES = 64      # possible shell states kept before collapsing to "unknown directory"
_LOOP_PASSES = 4      # loop bodies walked before a still-moving loop counts as unknown

_GIT_WORD = re.compile(r"\bgit(?:\.exe)?\b")
_COMMIT_WORD = re.compile(r"\bcommit\b")


def _loosen(text: str) -> str:
    return re.sub(r"[`'\"\\]", "", text.replace("\\\n", "").replace("`\n", "")).lower()


#: Programs that run no text: neither their arguments, nor their standard input, nor a
#: file they name. With literal words, text that reaches them is data. `printf` is not one
#: (`printf -v 'a[$(x)]'` evaluates a subscript), nor `sed` (`e`), `awk` (`system`),
#: `find`, `xargs`, `env` or any shell. The `cd` family moves the walk and runs nothing.
_RUNS_NO_TEXT = frozenset({"cat", "tee", "echo", "cd", "pushd", "popd", "chdir", "sl",
                           "set-location", "push-location", "pop-location"})

#: Walk node kinds that only sequence the commands inside them. Any other compound
#: (`if`, a loop, `case`, `(( ))`, `[[ ]]`, a function, a redirected compound) expands
#: words of its own, and bash may evaluate text there (an array subscript, `${x@P}`).
_SEQUENCING = frozenset({"simple", "ps", "seq", "group", "sub", "bg"})


def _literal(words: list) -> bool:
    """Every word is literal text: no expansion, substitution or unknown part."""
    return all(part[0] in ("lit", "tilde") for word in words for part in word.parts)


def _names_a_commit(text: str) -> bool:
    """The fail-closed net under the walk: `git` and `commit` both appear as words.

    Quotes, escapes and case are removed first. A command whose walk found no commit, or
    could not be parsed or walked, is still judged as a commit when this holds and the
    walk saw something that may run text it does not read (`_Walk.runs_text`), because an
    executor the walk does not model (`trap`, `cmd /c`, a shell reading stdin, an alias,
    `python -c`) may run that text. The guard did the same before it had a parser. The
    text is read twice: with backslashes deleted, so `g\\it` is `git`, and with each taken
    as `/`, so `C:\\Git\\cmd\\git.exe` keeps `git` as a word. Separate searches, not one
    pattern with `.*` between the words, keep it linear in the length of the command.
    """
    readings = (_loosen(text), _loosen(text.replace("\\", "/")))
    return any(_GIT_WORD.search(t) for t in readings) and \
        any(_COMMIT_WORD.search(t) for t in readings)


def _parser(text: str, dialect: str, nesting: int, bashisms: bool = True):
    return _Bash(text, nesting, bashisms) if dialect == "bash" else _Pwsh(text, nesting)


def _with(states: set, status: str) -> set:
    return {(cwd, old, stack, status) for cwd, old, stack, _ in states}


#: PowerShell common parameters that take a value, so a Set-Location target never is one.
_PS_VALUE_PARAMS = frozenset({
    "erroraction", "ea", "warningaction", "wa", "informationaction", "infa", "errorvariable",
    "ev", "warningvariable", "wv", "informationvariable", "iv", "outvariable", "ov",
    "outbuffer", "ob", "pipelinevariable", "pv", "stackname"})
_PS_SWITCH_PARAMS = frozenset({"passthru", "verbose", "vb", "debug", "db", "whatif", "wi",
                               "confirm", "cf"})


class _Walk(_Shell):
    """Walk a parsed command, keeping every state the shell could be in.

    A state is `(cwd, oldpwd, dirstack, status)`: the directory (None when it cannot be
    known), `cd -`'s target, the `pushd` stack, and the last exit status as `S`, `F` or
    `?`. `&&` and `||` split states by status, so `x && cd wt; git commit` commits from
    both directories and `cd wt && git commit` from `wt` alone. A `cd` is taken to
    succeed when its target exists, which is when it would; when the target does not
    exist yet, both outcomes are kept. `commits` collects each directory a `git commit`
    would run in.

    Variables and functions are not part of a state, so two rules keep them honest: a
    subshell (`( )`, a pipeline element, `&`, `$( )`) gets its own copy, and an assignment
    made where the walk cannot tell whether it runs (`&&`, `||`, a branch, a loop body)
    makes a value that differs from the current one unknown, and a function defined there
    is walked both as the function and as the program of the same name.
    """

    def __init__(self, base: pathlib.Path):
        super().__init__()
        self.base = base
        self.commits: list[pathlib.Path | _Maybe | None] = []
        #: Where the shell may run text the walk does not read: a program outside
        #: `_RUNS_NO_TEXT`, a word that is not literal, a compound that is not only a
        #: sequence. Empty means every word in the command is data, so the net in
        #: `commit_directories` has nothing that could run what it names.
        self.runs_text: list[pathlib.Path | None] = []
        self.steps = 0
        self.depth = 0
        self.exits: list[tuple[set, set]] = []  # (break, continue) states of each open loop
        self.locals: list[dict] = []  # per function call: the values `local` shadowed
        self.lastpipe = False         # `shopt` seen: the last pipeline element may persist
        self.piped = False            # walking a PowerShell pipeline element after the first
        self.bashisms = True  # how the shell being walked reads `_BASHISMS`: see `_nested`
        self.exported: set[str] = set()        # names `export` or `declare -x` gave
        self.exported_funcs: set[str] = set()  # functions `export -f` gave

    # -- scripts and lists -----------------------------------------------------------

    def script(self, text: str, dialect: str, states: set) -> set:
        parser = _parser(text, dialect, self.depth, self.bashisms)
        try:
            items, clean = parser.program(), True
        except (_Unparsed, _ArithIsCommand):
            items, clean = parser.complete, False
        if isinstance(parser, _Bash):
            odd, assigns = _untrusted_names(text)
            self.untrusted.update(odd, parser.arith_names())
            self.untrusted.update(name for at, name in assigns.items()
                                  if at not in parser.assign_at)
        out = self._list(items, states)
        if not clean and _names_a_commit(text):
            # The complete lines already ran and may have moved, and bash goes on after
            # some errors: a commit in the rest may run where they started or ended.
            self._maybe_commit(*(state[0] for state in states | out))
        return out

    def _maybe_commit(self, *directories: pathlib.Path | None) -> None:
        """Text that may run a commit the walk cannot see: judge where it starts, as a
        commit there and as text that may move on from there (`_Maybe`)."""
        self.commits.extend(directories)
        self.commits.extend(_Maybe(directory) for directory in directories)

    def _note_text(self, states: set, program: str | None, words: list) -> None:
        """Record where text the walk does not read may run (`runs_text`)."""
        if program not in _RUNS_NO_TEXT or not _literal(words):
            self.runs_text.extend(state[0] for state in states)

    def _nested(self, script: tuple[str, bool], dialect: str,
                directory: pathlib.Path | None, state: tuple) -> None:
        """A child shell: it starts in `directory`, and nothing it sets comes back.

        `dialect` "sh" is a shell that may not be bash (`sh` is dash on Debian, bash on
        macOS): where the readings differ (`_BASHISMS`) the script is walked under each, and
        what either finds counts. A child keeps an exported value; any other name the parent
        assigned is unknown to it (it may have come from the environment, which exports it),
        never absent, since an absent name would read as `_value`'s default. A function not
        known to be exported may or may not be there (`set -a` exports it).
        """
        if script[1]:
            self._maybe_commit(directory)  # its text cannot be known, so may hold a commit
            return
        text = script[0]
        joined = text.replace("\\\n", "")  # `$\<newline>[` is `$[` to bash
        sh = dialect == "sh" and any(b in joined for b in _BASHISMS)
        readings = [True, False] if sh else [True]
        dialect = "bash" if dialect == "sh" else dialect
        self.depth += 1
        saved = self.bashisms
        try:
            if self.depth > _MAX_NESTING:
                raise RuntimeError("shells nested too deeply to model")
            def child():
                self.vars = {k: v if k in self.exported else None for k, v in self.vars.items()}
                self.funcs = {k: f if k in self.exported_funcs else (f[0], True)
                              for k, f in self.funcs.items()}
                # OLDPWD is exported, so a child shell's `cd -` goes where the parent's would.
                return self.script(text, dialect, {(directory, state[1], (), "S")})

            for bashisms in readings:
                self.bashisms = bashisms
                self._scoped(child)
        finally:
            self.depth -= 1
            self.bashisms = saved

    def _list(self, items: list, states: set) -> set:
        for node, background in items:
            if not states:
                break
            if background:
                self._scoped(lambda node=node, states=states: self._and_or(node, states))
                states = _with(states, "S")
            else:
                states = self._and_or(node, states)
            if len(states) > _MAX_STATES:
                states = {(None, None, (), "?")}
        return states

    def _and_or(self, node: tuple, states: set) -> set:
        _, first, rest = node
        current = self._pipeline(first, states)
        for op, pipeline in rest:
            want = "S" if op == "&&" else "F"
            other = "F" if want == "S" else "S"
            run = {(c, o, k, want) for c, o, k, s in current if s in (want, "?")}
            skip = {(c, o, k, other) for c, o, k, s in current if s in (other, "?")}
            ran = self._maybe(lambda p=pipeline, r=run: self._pipeline(p, r)) if run else set()
            current = ran | skip
        return current

    def _pipeline(self, node: tuple, states: set) -> set:
        _, commands, negate = node
        if len(commands) == 1:
            out = self._command(commands[0], states)
        else:
            for command in commands[:-1]:  # each element of a bash pipeline is a subshell
                self._scoped(lambda c=command: self._command(c, states))
            if self.lastpipe:  # with lastpipe the last element runs in this shell
                out = self._maybe(lambda: self._command(commands[-1], states)) | \
                    _with(states, "?")
            else:
                self._scoped(lambda: self._command(commands[-1], states))
                out = _with(states, "?")
        if negate:
            flip = {"S": "F", "F": "S", "?": "?"}
            out = {(c, o, k, flip[s]) for c, o, k, s in out}
        return out

    def _subs(self, words: list, states: set) -> None:
        for word in words:
            for body in word.subs:
                self._scoped(lambda b=body: self._list(b, states))

    # -- commands --------------------------------------------------------------------

    def _command(self, node: tuple, states: set) -> set:
        self.steps += 1
        if self.steps > _MAX_STEPS or time.monotonic() > self.deadline:
            raise RuntimeError("command too complex to model")
        kind = node[0]
        if kind not in _SEQUENCING:
            self._note_text(states, None, [])
        own = {"simple": self._simple, "ps": self._ps, "if": self._if, "for": self._for,
               "case": self._case}.get(kind)
        if own is not None:
            return own(node, states)
        if kind == "sub":
            out = self._scoped(lambda: self._list(node[1], states))
            statuses = {s for *_, s in out}
            return _with(states, statuses.pop() if len(statuses) == 1 else "?")
        if kind == "bg":
            self._scoped(lambda: self._command(node[1], states))
            return _with(states, "S")
        if kind == "group":
            return self._list(node[1], states)
        if kind == "maybe":
            return self._maybe(lambda: self._list(node[1], states)) | _with(states, "?")
        if kind == "seq":
            piped = self.piped
            try:
                for index, command in enumerate(node[1]):
                    self.piped = index > 0
                    states = self._command(command, states)
            finally:
                self.piped = piped
            return _with(states, "?")
        if kind == "redir":
            self._subs(node[2], states)
            return self._command(node[1], states)
        if kind == "loop":
            return self._maybe(lambda: self._repeat(node[1], node[2], states, until=node[3]))
        if kind in ("arith", "cond"):
            self._subs(node[1], states)
            return _with(states, "?")
        if kind == "func":
            known = self.funcs.get(node[1])
            self.funcs[node[1]] = (node[2], bool(self.cond) or (known is not None and known[1]))
            return _with(states, "S")
        raise RuntimeError(f"unknown node {kind}")

    def _if(self, node: tuple, states: set) -> set:
        _, clauses, otherwise = node
        result: set = set()
        flow = states
        for number, (cond, body) in enumerate(clauses):
            if number:
                tested = self._maybe(lambda c=cond, f=flow: self._list(c, f))
            else:
                tested = self._list(cond, flow)
            taken = {(c, o, k, "S") for c, o, k, s in tested if s != "F"}
            flow = {(c, o, k, "F") for c, o, k, s in tested if s != "S"}
            if taken:
                result |= self._maybe(lambda b=body, t=taken: self._list(b, t))
        if otherwise is not None:
            result |= self._maybe(lambda: self._list(otherwise, flow)) if flow else set()
        else:
            result |= _with(flow, "S")
        return result

    def _for(self, node: tuple, states: set) -> set:
        """A `for` over words it can read runs once per word; any other runs any number of times."""
        _, name, words, body = node
        self._subs(words, states)
        lists = [[f for w in words for f in self._fields(w, st)] for st in states]
        known = bool(lists) and all(fields == lists[0] for fields in lists) and not any(
            unknown for _, unknown in lists[0])
        if name is None or not known or len(lists[0]) > _LOOP_PASSES * 4:
            if name is not None:
                self.vars[name] = None
            return self._maybe(lambda: self._repeat(None, body, states))
        self.exits.append((set(), set()))
        try:
            for text, _ in lists[0]:
                self._set(name, text)  # the `cond` and PWD/OLDPWD rules hold here too
                states = self._list(body, states) | self.exits[-1][1]
                self.exits[-1][1].clear()
                if not states:
                    break
        finally:
            breaks = self.exits.pop()[0]
        return _with(states, "S") | _with(breaks, "S")

    def _repeat(self, cond: list | None, body: list, states: set, until: bool = False) -> set:
        """States after a loop whose body runs any number of times, `break` included."""
        go = "F" if until else "S"
        self.exits.append((set(), set()))  # states leaving by `break`, by `continue`
        result: set = set()
        seen: set = set()
        frontier = set(states)
        settled = False
        try:
            for _ in range(_LOOP_PASSES):
                if cond is None:
                    result |= frontier
                    entering = frontier
                else:
                    tested = self._list(cond, frontier)
                    result |= {(c, o, k, "S") for c, o, k, s in tested if s != go}
                    entering = {(c, o, k, go) for c, o, k, s in tested if s in (go, "?")}
                seen |= {state[:3] for state in frontier}
                after = self._list(body, entering) if entering else set()
                after |= self.exits[-1][1]
                self.exits[-1][1].clear()
                frontier = {state for state in after if state[:3] not in seen}
                if not frontier:
                    settled = True
                    break
        finally:
            breaks = self.exits.pop()[0]
        result |= _with(breaks, "S")
        if not settled:  # still moving after every pass: it could end anywhere
            result.add((None, None, (), "?"))
        return result

    def _case(self, node: tuple, states: set) -> set:
        _, subject, arms = node
        self._subs([subject, *(p for patterns, _, _ in arms for p in patterns)], states)
        result = _with(states, "S")
        carry: set = set()
        for _, body, end in arms:
            out = self._maybe(lambda b=body, c=carry: self._list(b, set(states) | c))
            result |= out
            carry = out if end in (";&", ";;&") else set()
        return result

    # -- simple commands -------------------------------------------------------------

    def _simple(self, node: tuple, states: set) -> set:
        _, assigns, words, extra = node
        self._subs(assigns + words + extra, states)

        def one(state: tuple) -> set:
            fields = [f for w in words for f in self._fields(w, state)]
            self._note_text({state}, _program(fields[0]) if fields else "cd",
                            assigns + words + extra)
            if fields:
                # `D=v cmd`: a function or `eval` sees D=v and an external program does not,
                # and bash restores D after. Rather than model which, D is unknown from here.
                self.untrusted.update(self._assignment(w, state)[0] for w in assigns)
                # The program word is expanded too: `gi?` beside a file `git` runs git.
                fields[0] = self._expand(fields[0], state[0])
                return self._run(fields, state)
            for word in assigns:
                name, value = self._assignment(word, state)
                self.ifs_changed = self.ifs_changed or name == "IFS"
                self._set(name, value)
            return {state[:3] + ("S",)}

        return self._per_state(states, one)

    def _run(self, fields: list, state: tuple) -> set:
        name = fields[0][0] if not fields[0][1] else None
        bypass = False  # `command` and `builtin` skip shell functions
        while name in ("builtin", "command") and len(fields) > 1:
            if name == "command" and fields[1][0] in ("-v", "-V"):
                return {state[:3] + ("?",)}
            bypass = True
            fields = fields[1:]
            if fields[0] == ("-p", False) and len(fields) > 1:
                fields = fields[1:]
            name = fields[0][0] if not fields[0][1] else None
        if not bypass and name in self.funcs:  # bash looks functions up before builtins
            body, partial = self.funcs[name]
            out = self._call(name, body, state)
            return out | self._builtin(name, fields, state) if partial else out
        return self._builtin(name, fields, state)

    def _call(self, name: str | None, body: tuple, state: tuple) -> set:
        if self.depth >= _MAX_NESTING:
            raise RuntimeError("functions nested too deeply to model")
        self.depth += 1
        self.locals.append({})
        try:
            return self._command(body, {state})
        finally:
            self.depth -= 1
            for key, old in self.locals.pop().items():
                if old is _MISSING:
                    self.vars.pop(key, None)
                else:
                    self.vars[key] = old

    def _builtin(self, name: str | None, fields: list, state: tuple) -> set:
        args = fields[1:]
        if name == "cd":
            return self._cd(args, state)
        if name == "pushd":
            return self._pushd(args, state)
        if name == "popd":
            return self._popd(args, state)
        if name == "eval":
            return self._eval(args, "bash", state)
        if name == "exit":
            return set()
        if name in ("break", "continue"):
            return self._leave(name, args, state)
        if name in ("true", ":"):
            return {state[:3] + ("S",)}
        if name == "false":
            return {state[:3] + ("F",)}
        if name == "local" and not self.locals:
            return {state[:3] + ("F",)}  # outside a function bash refuses it and assigns nothing
        if name in _DECLARATIONS:
            self._declare(name, args, state)
            return {state[:3] + ("S",)}
        if name in ("unset", "read", "mapfile", "readarray"):
            for text, unknown in args:
                if not unknown and _NAME.fullmatch(text):
                    self._set(text, "" if name == "unset" else None)
            return {state[:3] + ("?",)}
        self._note_effects(name, args)
        self._programs(fields, state)
        return {state[:3] + ("?",)}

    def _declare(self, name: str | None, args: list, state: tuple) -> None:
        """`export`, `declare` and the other declaration builtins, given `args`."""
        flags = "".join(t[1:] for t, u in args if u or (t.startswith(("-", "+")) and t != "-"))
        if "n" in flags or any(u and "=" not in t for t, u in args):
            # A nameref (`-n`, or a word that may be it): `R=v` may write any name.
            self._forget(permanent=True)
        if name == "export" or "x" in flags:  # what a child shell will see
            names = {t.partition("=")[0].rstrip("+") for t, u in args
                     if not u and not t.startswith(("-", "+"))}
            (self.exported_funcs if "f" in flags else self.exported).update(names)
        for text, unknown in args:
            key, eq, value = text.partition("=")
            append = key.endswith("+")
            key = key.rstrip("+")
            if not (eq and _NAME.fullmatch(key)):
                continue
            if name == "local":
                self.locals[-1].setdefault(key, self.vars.get(key, _MISSING))
            if append:
                old = self._value(key, state)
                value = None if old is None or unknown else old + value
            # With an option (-l, -u, -i, -a...) the stored value is transformed.
            self._set(key, None if unknown or flags else value)

    def _note_effects(self, name: str | None, args: list) -> None:
        """What `source`, `printf -v`, `shopt`, `set` or an unknown program may have changed."""
        if name in ("source", "."):
            self._forget()  # a file this guard cannot read runs in this shell
        if name == "printf":
            for at, (text, _) in enumerate(args[:-1]):
                if text == "-v" and not args[at + 1][1]:
                    self.vars[args[at + 1][0]] = None
        if name == "shopt" and any(u or "lastpipe" in t for t, u in args):
            self.lastpipe = True
        if name is None or (name in ("set", "shopt") and _changes_globs(args)):
            # nocaseglob, nullglob, dotglob, `set -f`, ...; and a program the walk cannot
            # name may be `set` or `shopt` (STAKES-003).
            self.globs_changed = True

    def _programs(self, fields: list, state: tuple, unknown_program: bool = True) -> None:
        """Record a `git commit` among `fields`, and walk any shell they start with a script."""
        if unknown_program and fields[0][1] and (len(fields) == 1 or fields[1][1]):
            # The program and what it is told to do are both unknown: it may be a commit.
            # The fields after them are still read, for a commit or shell they name.
            self._maybe_commit(state[0])
        names = [_program(field) for field in fields]
        found, directory = _git_commit(fields, state[0], names, self._expand)
        if found:
            self.commits.append(directory)
        envs = _envs_before(names)
        for index, program in enumerate(names):
            if program in _POSIX_SHELLS:
                script = _shell_script(fields[index + 1:])
                if script is not None:
                    start = _env_directory(fields, state[0], index, envs, self._expand)
                    at = next(k for k in range(index + 1, len(fields)) if fields[k] is script)
                    saved = self.globs_changed
                    # `bash -f -c`, `-o noglob`, `-O nocaseglob`: the child expands otherwise
                    self.globs_changed = saved or _changes_globs(fields[index + 1:at])
                    try:
                        self._nested(script, "bash" if program == "bash" else "sh", start,
                                     state)
                    finally:
                        self.globs_changed = saved
            elif program in ("pwsh", "powershell"):
                script, workdir = _pwsh_script(fields[index + 1:], program == "powershell")
                if script is not None:
                    start = _env_directory(fields, state[0], index, envs, self._expand)
                    where = start if workdir is None else _join(
                        start, self._expand(workdir, state[0]))  # bash expands it (BUG-004)
                    self._nested(script, "ps", where, state)

    def _leave(self, name: str, args: list, state: tuple) -> set:
        """`break N` leaves N loops and `continue N` resumes the Nth: the rest is skipped."""
        if not self.exits:
            return {state[:3] + ("?",)}  # outside a loop bash warns and carries on
        slot = 0 if name == "break" else 1
        count = args[0] if args else ("1", False)
        if count[1] or not count[0].isdigit() or int(count[0]) < 1:
            for exits in self.exits:  # a count it cannot read: any enclosing loop
                exits[slot].add(state)
            return set()
        levels = min(int(count[0]), len(self.exits))
        for exits in self.exits[-levels:-1]:
            exits[0].add(state)  # the loops in between are left
        self.exits[-levels][slot].add(state)
        return set()

    def _eval(self, args: list, dialect: str, state: tuple) -> set:
        if any(unknown for _, unknown in args):
            self._maybe_commit(state[0])  # its text cannot be known, so may hold a commit
            self._forget()  # and it runs in this shell, so it may set any variable
            return {state[:3] + ("?",)}
        self.depth += 1
        try:
            if self.depth > _MAX_NESTING:
                raise RuntimeError("evals nested too deeply to model")
            return self.script(" ".join(text for text, _ in args), dialect, {state})
        finally:
            self.depth -= 1

    def _move(self, state: tuple, target: pathlib.Path | None, stack: tuple,
              certain: bool = True) -> set:
        cwd, old, _, _ = state
        moved = (target, cwd, stack, "S")
        if target is not None and certain and target.is_dir():
            return {moved}
        return {moved, state[:3] + ("F",)}  # an unknown place may not exist: `cd` may fail

    def _cd(self, args: list, state: tuple) -> set:
        cwd, old, stack, _ = state
        i = 0
        while i < len(args) and not args[i][1] and args[i][0].startswith("-") and args[i][0] != "-":
            i += 1
            if args[i - 1][0] == "--":
                break
        rest = args[i:]
        certain = len(rest) <= 1
        if not rest:
            target = self._home(state)
        elif rest[0] == ("-", False):
            # bash goes to $OLDPWD: unknown once assigned or written where the walk cannot see
            target = None if self._value("OLDPWD", state) is None else old
        else:
            expanded = self._expand(rest[0], cwd)
            target = self._cdpath(cwd, expanded, state)
            # A match read before the command runs may not be the shell's (SEC-003).
            certain = certain and expanded is rest[0]
        return self._move(state, target, stack, certain=certain)

    def _cdpath(self, cwd: pathlib.Path | None, field: tuple, state: tuple):
        """`cd`'s target: a plain relative name is looked up along CDPATH first, as bash does.

        Only a CDPATH the command assigns is used: the hook's environment is not the
        shell's (`_value`), and the Bash tool's shell rarely sets one.
        """
        text, unknown = field
        target = _join(cwd, field)
        if unknown or cwd is None or text.startswith(("/", "./", "../")) or text in (".", ".."):
            return target
        if self.opaque or "CDPATH" in self.untrusted:
            return None  # written somewhere the walk does not model (see `_value`)
        cdpath = self.vars.get("CDPATH")
        if cdpath is None and "CDPATH" in self.vars:
            return None  # assigned, but to a value this walk cannot know
        for entry in (cdpath or "").split(os.pathsep if os.name == "nt" and ";" in (cdpath or "")
                                          else ":"):
            entry = entry or "."
            candidate = _join(cwd, (os.path.join(entry, text), False))
            if candidate is not None and candidate.is_dir():
                return candidate
        return target

    def _pushd(self, args: list, state: tuple) -> set:
        cwd, old, stack, _ = state
        args = [a for a in args if a != ("--", False)]
        if args and args[0] == ("-n", False):
            pushed = (_join(cwd, self._expand(args[1], cwd)),) if len(args) > 1 else ()
            return {(cwd, old, pushed + stack, "S")}
        if not args:
            if not stack:
                return {state[:3] + ("F",)}
            return self._move(state, stack[0], (cwd,) + stack[1:])
        target = self._expand(args[0], cwd)
        text, unknown = target
        if unknown or (text[:1] in "+-" and text[1:].isdigit()):
            return {(None, cwd, (cwd,) + stack, "?")}
        return self._move(state, _join(cwd, target), (cwd,) + stack,
                          certain=target is args[0])  # SEC-003, as in `_cd`

    def _popd(self, args: list, state: tuple) -> set:
        cwd, old, stack, _ = state
        if any(a != ("+0", False) and a != ("--", False) for a in args):
            return {(cwd, old, stack[1:], "?")}  # `-n`, `+N`: the stack changes, not the cwd
        if not stack:
            return {state[:3] + ("F",)}
        return self._move(state, stack[0], stack[1:])

    # -- PowerShell commands -----------------------------------------------------------

    def _ps(self, node: tuple, states: set) -> set:
        _, words, blocks, called = node
        for block in blocks:
            states = self._command(block, states)
        self._subs(words, states)
        if not words:
            return states

        def one(state: tuple) -> set:
            assignment = self._ps_assignment(words)
            if assignment is not None:
                key, command = assignment
                out = {state[:3] + ("S",)}
                if command:  # `$x = git commit`: the right side is a command, and it runs
                    fields = [f for w in command for f in self._fields(w, state, split=False)]
                    out = self._ps_run(fields, state) if fields else out
                self.vars[key] = None
                return out
            fields = [f for w in words for f in self._fields(w, state, split=False)]
            self._note_text({state}, _program(fields[0]) if fields else "cd", words)
            return self._ps_run(fields, state, called) if fields else {state[:3] + ("S",)}

        return self._per_state(states, one)

    def _ps_assignment(self, words: list) -> tuple[str, list] | None:
        """`$x <op> <value>` or `$env:X <op> <value>`: (key, the command its right side runs).

        The right side is a command when it is more than one word, or one bareword:
        PowerShell runs `$out = git commit -m x` and `$x = child` alike. The value itself is
        never kept: PowerShell's operators, casts, scopes, loops and variable cmdlets are not
        modelled, so a value the walk computed could be a wrong known one.
        """
        first = words[0].parts
        if not first or first[0][0] != "var":
            return None
        words = _split_ps_operator(words)
        first = words[0].parts
        op = words[1].plain() if len(first) == 1 and len(words) >= 2 else None
        if op not in _PS_ASSIGN_OPS:
            return None
        right = words[2:]
        if len(right) != 1:
            return first[0][1], right
        parts = right[0].parts
        bare = bool(parts) and parts[0][0] == "lit" and not parts[0][2] \
            and not re.fullmatch(r"[\d.]+", parts[0][1])
        return first[0][1], right if bare else []

    def _ps_run(self, fields: list, state: tuple, called: bool = False) -> set:
        name = _program(fields[0])
        args = fields[1:]
        if name in ("cd", "chdir", "sl", "set-location"):
            return self._ps_cd(args, state, push=False)
        if name in ("pushd", "push-location"):
            return self._ps_cd(args, state, push=True)
        if name in ("popd", "pop-location"):
            return self._popd([], state)
        if name in ("iex", "invoke-expression"):
            script = [a for a in args if a[1] or not a[0].startswith("-")][:1]
            if not script:  # it reads its script from the pipeline
                self._maybe_commit(state[0])
                return {state[:3] + ("?",)}
            return self._eval(script, "ps", state)
        if name == "exit":
            return set()
        if name in ("break", "continue"):
            return self._leave(name, args, state)
        # Without `&`, a statement that starts with a variable is an expression, not a
        # program: PowerShell runs no command for `$LASTEXITCODE` or `$x.Count`.
        self._programs(fields, state, unknown_program=called)
        out = {state[:3] + ("?",)}
        if (name is None or "." in fields[0][0] or "::" in fields[0][0]) and \
                any("location" in text.lower() for text, _ in fields):
            # A method or a command the walk cannot name that talks about the location
            # (`$ExecutionContext.SessionState.Path.SetLocation(...)`) may move it.
            out.add((None, state[0], state[2], "?"))
        return out

    def _ps_cd(self, args: list, state: tuple, push: bool) -> set:
        cwd, old, stack, _ = state
        target = None
        literal = False  # -LiteralPath (alias -PSPath, -LP) takes no wildcards; -Path does
        i = 0
        while i < len(args):
            text, unknown = args[i]
            if not unknown and text.startswith("-") and len(text) > 1:
                name, colon, value = text[1:].partition(":")
                name = name.lower()
                takes_path = name == "lp" or any(
                    full.startswith(name) for full in ("path", "literalpath", "pspath"))
                if takes_path:
                    literal = not "path".startswith(name)
                    if colon:
                        target = (value, False)
                    elif i + 1 < len(args):
                        target = args[i + 1]
                        i += 1
                elif name in _PS_VALUE_PARAMS:
                    i += 0 if colon else 1
                elif name not in _PS_SWITCH_PARAMS:
                    return {(None, cwd, stack, "?")}  # a parameter it does not know
                i += 1
                continue
            if target is None:
                target = args[i]
            i += 1
        pushed = (cwd,) + stack if push else stack
        if target is None:
            if self.piped:  # `'child' | Set-Location`: the path comes from the pipeline
                return {(None, cwd, pushed, "?")}
            if push:
                return {state[:3] + ("S",)}
            return {(self._home(state), cwd, stack, "S"), state[:3] + ("S",)}
        if target in (("-", False), ("+", False)):
            return {(None, cwd, pushed, "S")}
        expanded = target if literal else self._expand(target, cwd, ps=True)
        return self._move(state, _join(cwd, expanded), pushed,
                          certain=expanded is target)  # SEC-003, as in `_cd`


def commit_directories(command: str, base: pathlib.Path,
                       dialect: str = "bash") -> list[pathlib.Path | _Maybe | None]:
    """The directory each `git commit` in `command` would run in, starting from `base`.

    Empty when no commit would run. None stands for a commit whose directory the command
    does not let us know, a `_Maybe` for text that may run a commit the walk cannot see
    (`_commit_roots` judges the two differently). `dialect` is `bash` or `ps`
    (PowerShell). Fails closed twice over: when the walk raises (a bound, recursion, its
    deadline), the commits it already found are kept and None is added, since the
    directory it had reached is lost; when it finds no commit but the text names one
    (`_names_a_commit`), a `_Maybe` is returned for each place the walk saw that may run
    text it does not read (`_Walk.runs_text`), starting where that place runs. Text that
    reaches only programs that run none (`cat > notes.md <<'EOF'`) is data, so it is not.
    """
    walk = _Walk(base)
    try:
        walk.script(command, dialect, {(base, None, (), "S")})
    except Exception:  # noqa: BLE001 (a fault in the model must not hide a commit)
        walk.commits.append(None)  # where the walk had got to is lost: judge every open run
    if not walk.commits and _names_a_commit(command):
        walk.commits.extend(_Maybe(directory) for directory in walk.runs_text)
    return list(dict.fromkeys(walk.commits))
