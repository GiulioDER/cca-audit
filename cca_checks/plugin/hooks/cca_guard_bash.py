"""How the commit guard reads bash: its parser, the separator scan, the names it cannot trust.

Loaded by path from beside `cca_pipeline_guard.py`; the standard library only.
"""

from __future__ import annotations

import importlib.util
import pathlib
import re
import sys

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
_unknown_word = _words._unknown_word
_Unparsed = _words._Unparsed
_Word = _words._Word

#: What a comment must not contain: if bash reads its `#` literally, any of these runs.
_HIDES_A_COMMAND = (";", "&", "|", "`", "$(", "<(", ">(", "${")


def _comment_end(text: str, i: int) -> int | None:
    """Where the comment at `text[i]` ends, or None when it may hide a command."""
    newline = text.find("\n", i)
    comment = text[i:] if newline == -1 else text[i:newline]
    # Bash keeps `#` literal in contexts this scanner does not model (extglob
    # `@(#a|b)`, quotes nested in `${...}`). A comment can hide a command only on
    # its own line, so refuse one that holds a separator or a substitution.
    if any(token in comment for token in _HIDES_A_COMMAND):
        return None
    return len(text) if newline == -1 else newline


def _separator(text: str, i: int) -> str | None:
    """The separator at `text[i]`, named as a refusal names it; the `&` of `2>&1` is none."""
    ch = text[i]
    if ch == "&" and (text[i - 1:i] in ("<", ">") or text[i + 1:i + 2] == ">"):
        return None
    if ch in ";&|\n":
        return "newline" if ch == "\n" else ch
    return None


def chained_with(command: str) -> str | None:
    """The first shell separator outside quotes in `command`, or None when it is lone.

    The guard runs BEFORE the command, so it judges the tree as it is now. An edit
    chained ahead of the commit (`<edit> && git add f && git commit`) would change the
    tree after that judgement. The scanner models enough of bash to fail closed on such
    a chain, not all of it: single quotes, double quotes, and an unquoted `#` at a word
    start opening a comment to the end of the line; `#` inside unquoted `${...}` and
    `((...))` stays literal, and a comment that holds a separator or a substitution is
    refused, because bash keeps `#` literal in contexts not modelled here (extglob
    `@(...)`, quotes nested in `${...}`). A redirection (`2>&1`, `&>`) is not a
    separator and a backslash-newline is a line continuation. A scan that ends inside a
    quote is refused: the quoting was not understood, so the command cannot be shown
    lone. Parked to a human by run 20261011T121347Z: command substitution (`$(...)`,
    backticks) is not inspected (finding V11), and `$'...'` is read as a plain single
    quote (the ANSI-C part of V03; bash lexes `$$'` differently from `$'`).
    """
    text = command.strip()
    quote = None
    word_start = True
    nest: list[str] = []  # open `${` and `((`, inside which bash reads `#` literally
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            if ch == "'":
                quote = None
        elif ch == "\\":
            i += 2
            word_start = False
            continue
        elif ch == "$" and text[i + 1:i + 2] == "{":
            if quote is None:
                nest.append("}")
            i += 2
            word_start = False
            continue
        elif quote == '"':
            if ch == '"':
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(" and text[i + 1:i + 2] == "(":
            nest.append("))")
            i += 2
            word_start = True
            continue
        elif nest and text.startswith(nest[-1], i):
            i += len(nest.pop())
            word_start = False
            continue
        elif ch == "#" and word_start and not nest:
            end = _comment_end(text, i)
            if end is None:
                return "comment holding a command separator"
            i = end  # the newline that ends the comment is still a separator
            continue
        elif separator := _separator(text, i):
            return separator
        word_start = quote is None and ch in " \t()"
        i += 1
    return "unterminated quote" if quote else None


class _ArithIsCommand(Exception):
    """`$((` or `((` that is really two parentheses: bash re-reads it as a subshell."""

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BRACED_NAME = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\}")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
_DECLARATIONS = ("export", "declare", "typeset", "local", "readonly")  # builtins taking NAME=v
_ARRAY_START = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_TILDE = re.compile(r"~([A-Za-z0-9_.-]*)")
_ANSI_C = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
           "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_ANSI_C_CODE = re.compile(
    r"x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})")


def _brace_expands(raw: str) -> bool:
    """Whether `raw` holds `{...}` with a `,` or `..` and no brace inside: a brace expansion.

    A loop, not a regex: `\\{[^{}]*(?:,|\\.\\.)[^{}]*\\}` backtracks quadratically on `{,,,,`,
    and a regex runs in C, where the watchdog thread cannot interrupt it.
    """
    opened = separated = False
    for at, c in enumerate(raw):
        if c == "{":
            opened, separated = True, False
        elif c == "}":
            if opened and separated:
                return True
            opened = False
        elif opened and (c == "," or (c == "." and raw.startswith("..", at))):
            separated = True
    return False


def _heredoc_delimiter(raw: str) -> str:
    """The delimiter bash compares lines with: the word after quote removal."""
    out, i = [], 0
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw):
            out.append(raw[i + 1])
            i += 2
            continue
        if raw[i] not in "'\"":
            out.append(raw[i])
        i += 1
    return "".join(out)


_BASH_OPS = ("((", "&&", "||", ";;&", ";;", ";&", "|&", "&>>", "&>", "<<<", "<<-", "<<", "<>",
             "<&", ">>", ">&", ">|", ";", "&", "|", "(", ")", "<", ">")
_REDIRECTS = frozenset({"<", ">", ">>", ">|", "<>", "<&", ">&", "&>", "&>>", "<<", "<<-", "<<<"})
#: Text a POSIX shell such as dash reads otherwise than bash: `$[` is text there, and `&>`
#: is `&` then `>`. A nested `sh` script holding one is walked under both readings.
_BASHISMS = ("$[", "&>")
_CASE_ENDS = frozenset({";;", ";&", ";;&"})
_ALWAYS_STOP = frozenset({")"}) | _CASE_ENDS
_WORD_END = " \t\n;&|()<>"
_QUOTING_MODES = ("word", "brace", "bracket", "arith", "group")
#: What opens and closes each mode of `_Bash._parts` that has a delimiter.
_DELIMITERS = {"dq": '"', "brace": "{}", "bracket": "[]", "arith": "()", "group": "()"}


class _Bash:
    """A recursive descent parser for the bash grammar, close enough to judge a commit.

    It parses to tuples: a list is `[(and_or, background)]`, an and-or list is
    `("andor", pipeline, [(op, pipeline)])`, a pipeline `("pipe", [command], negated)`,
    and a command one of `simple`, `sub`, `group`, `if`, `loop`, `for`, `case`, `arith`,
    `cond`, `func`, `bg` or `redir`. `complete` holds the top-level items finished by a
    newline, which bash has already run when a later line turns out to be malformed.
    """

    def __init__(self, text: str, nesting: int = 0, bashisms: bool = True):
        if nesting > _MAX_NESTING:
            raise _Unparsed("nested too deeply")
        self.s = text
        self.i = 0
        self.nesting = nesting
        self.bashisms = bashisms  # bash's reading of `_BASHISMS`, else dash's
        self.heredocs: list[tuple] = []
        self.tok: tuple | None = None
        self.complete: list = []
        # Offsets of `$((` already shown to be `$( (`: retrying each one as arithmetic
        # again would re-parse every deeper `$((` twice per level, which is exponential.
        self.not_arith: set[int] = set()
        # Where bash itself reads arithmetic, by this parser's rules (quotes, `$(...)`, `case`
        # patterns): an assignment there is one the walk does not model.
        self.arith_spans: list[tuple[int, int]] = []
        self.sub_arith_names: set[str] = set()  # the same, from backquote and heredoc text
        # Offsets of the assignment words the walk applies: a command's leading `NAME=v`,
        # and `NAME=v` given to a declaration builtin. Any other `NAME=` is not modelled.
        self.assign_at: set[int] = set()

    def arith_names(self) -> set[str]:
        """Every name inside the arithmetic read so far, scanning each character once."""
        names, covered = set(self.sub_arith_names), 0
        for start, end in sorted(self.arith_spans):  # nested spans overlap: skip the overlap
            if end > covered:
                names.update(_NAME.findall(self.s, max(start, covered), end))
                covered = end
        return names

    # -- tokens --------------------------------------------------------------------

    def peek(self) -> tuple:
        if self.tok is None:
            self.tok = self._token()
        return self.tok

    def next(self) -> tuple:
        tok = self.peek()
        self.tok = None
        return tok

    def _token(self) -> tuple:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t":
                self.i += 1
            elif s.startswith("\\\n", self.i):
                self.i += 2
            elif c == "#":  # a token starts a word, and a `#` starting a word is a comment
                end = s.find("\n", self.i)
                self.i = len(s) if end < 0 else end
            else:
                break
        if self.i >= len(s):
            return ("eof", None)
        if s[self.i] == "\n":
            self.i += 1
            self._heredoc_bodies()
            return ("nl", None)
        if not (s[self.i] in "<>" and s.startswith("(", self.i + 1)):
            for op in _BASH_OPS:
                if s.startswith(op, self.i) and (self.bashisms or op not in ("&>", "&>>")):
                    self.i += len(op)
                    return ("op", op)
        word = self._word()
        text = word.plain()
        if text is not None and text.isdigit() and self.i < len(s) and s[self.i] in "<>":
            return ("io", None)  # the `2` of `2>&1`, not an argument
        return ("word", word)

    def _word(self) -> _Word:
        word = _Word()
        start = self.i
        self._parts(word, "word")
        if self.i == start:
            raise _Unparsed(f"unexpected {self.s[self.i]!r}")
        word.raw = self.s[start:self.i]
        word.start = start
        return word

    def _parts(self, word: _Word, mode: str) -> None:
        """Read the parts of `word` in `mode`: word, dq, brace, arith, group or heredoc."""
        s = self.s
        quoted = mode in ("dq", "heredoc")
        delimiters = _DELIMITERS.get(mode, "")
        depth = 0
        begin = self.i
        while self.i < len(s):
            c = s[self.i]
            if mode == "word" and c in _WORD_END:
                if c in "<>" and s.startswith("(", self.i + 1) and word.empty():
                    self.i += 2
                    self._substitution(word, quoted)
                    continue
                if c == "(" and self._glob_group(word):
                    continue
                return
            if c in delimiters:
                depth = self._delimiter(mode, c, depth, begin)
                if depth < 0:
                    return
            if c == "\\":
                self._backslash(word, mode, quoted)
                continue
            if c == "'" and mode in _QUOTING_MODES:
                self._single(word)
                continue
            if c == '"' and mode in _QUOTING_MODES:
                self.i += 1
                word.lit("", True)
                self._parts(word, "dq")
                continue
            if c == "$":
                self._dollar(word, mode, quoted)
                continue
            if c == "`":
                self._backtick(word, mode, quoted)
                continue
            match = _TILDE.match(s, self.i) if mode == "word" and word.empty() else None
            if match is not None:
                end = match.end()
                if end == len(s) or s[end] in _WORD_END or s[end] == "/":
                    word.parts.append(("tilde", match.group(1)))
                    self.i = end
                    continue
            word.lit(c, quoted)
            self.i += 1
        if mode in ("dq", "brace", "bracket", "arith", "group"):
            raise _Unparsed(f"unterminated {mode}")

    def _delimiter(self, mode: str, c: str, depth: int, begin: int) -> int:
        """The nesting depth after the delimiter `c`; below zero when it closed `mode`, and
        then it has been read."""
        if c in "{[(":
            return depth + 1
        if depth:
            return depth - 1
        if mode == "arith":
            if not self.s.startswith("))", self.i):
                raise _ArithIsCommand()
            self.i += 2
            self.arith_spans.append((begin, self.i))
        else:
            self.i += 1
        return -1

    def _backslash(self, word: _Word, mode: str, quoted: bool) -> None:
        nxt = self.s[self.i + 1:self.i + 2]
        if nxt == "\n":
            self.i += 2
            return
        if mode in _QUOTING_MODES or (mode == "dq" and nxt and nxt in '$`"\\') or (
                mode == "heredoc" and nxt and nxt in "$`\\"):
            word.lit(nxt, True)
            self.i += 2
            return
        word.lit("\\", quoted)
        self.i += 1

    def _single(self, word: _Word) -> None:
        end = self.s.find("'", self.i + 1)
        if end < 0:
            raise _Unparsed("unterminated single quote")
        word.lit(self.s[self.i + 1:end], True)
        self.i = end + 1

    def _glob_group(self, word: _Word) -> bool:
        """`@(a|b)` (extglob) or `x=(a b)` (array): a `(` bash keeps inside the word."""
        text = word.plain()
        array = text is not None and _ARRAY_START.fullmatch(text) is not None
        if not array and not (not word.empty() and self.s[self.i - 1] in "@!?*+"):
            return False
        self.i += 1
        inner = _Word()
        self._parts(inner, "group")
        word.subs += inner.subs
        word.parts.append(("unknown", False))
        return True

    def _dollar(self, word: _Word, mode: str, quoted: bool) -> None:
        s = self.s
        at = self.i + 1
        while s.startswith("\\\n", at):  # `$\<newline>[`: bash joins the lines, then reads `$[`
            at += 2
        self.i = at - 1  # from here on `$` is taken to sit just before `s[at]`
        nxt = s[self.i + 1:self.i + 2]
        if nxt == "'" and mode in _QUOTING_MODES:
            self.i += 2
            word.lit(self._ansi_c(), True)
            return
        if nxt == '"' and mode in _QUOTING_MODES:
            self.i += 2
            word.lit("", True)
            self._parts(word, "dq")
            return
        if nxt == "[" and self.bashisms:  # `$[ ]`, the old form of `$(( ))`
            self.i += 2
            begin = self.i
            inner = _Word()
            self._parts(inner, "bracket")
            self.arith_spans.append((begin, self.i))
            word.subs += inner.subs
            word.parts.append(("unknown", quoted))
            return
        if s.startswith("((", self.i + 1) and self.i not in self.not_arith:
            save = self.i
            self.i += 3
            inner = _Word()
            try:
                self._parts(inner, "arith")
            except _ArithIsCommand:
                self.not_arith.add(save)
                self.i = save + 2
                self._substitution(word, quoted)
                return
            word.subs += inner.subs
            word.parts.append(("unknown", quoted))
            return
        if nxt == "(":
            self.i += 2
            self._substitution(word, quoted)
            return
        if nxt == "{":
            self.i += 2
            match = _BRACED_NAME.match(s, self.i)
            if match:
                word.parts.append(("var", match.group(1), quoted))
                self.i = match.end()
                return
            inner = _Word()
            self._parts(inner, "brace")
            word.subs += inner.subs
            word.parts.append(("unknown", quoted))
            return
        match = _NAME.match(s, self.i + 1)
        if match:
            word.parts.append(("var", match.group(0), quoted))
            self.i = match.end()
            return
        if nxt and nxt in "@*#?$!-0123456789":
            word.parts.append(("unknown", quoted))
            self.i += 2
            return
        word.lit("$", quoted)
        self.i += 1

    def _ansi_c(self) -> str:
        s, out = self.s, []
        while self.i < len(s):
            c = s[self.i]
            if c == "'":
                self.i += 1
                return "".join(out)
            if c == "\\" and self.i + 1 < len(s):
                nxt = s[self.i + 1]
                if nxt in _ANSI_C:
                    out.append(_ANSI_C[nxt])
                    self.i += 2
                    continue
                match = _ANSI_C_CODE.match(s, self.i + 1)
                if match:
                    digits = next(g for g in match.groups() if g)
                    try:
                        out.append(chr(int(digits, 8 if match.group(4) else 16)))
                    except (ValueError, OverflowError):
                        out.append(_UNKNOWN)
                    self.i = match.end()
                    continue
                out.append("\\" + nxt)
                self.i += 2
                continue
            out.append(c)
            self.i += 1
        raise _Unparsed("unterminated $'")

    def _substitution(self, word: _Word, quoted: bool) -> None:
        """The program of `$(...)`, `<(...)` or `>(...)`, after its opening parenthesis."""
        self.nesting += 1
        if self.nesting > _MAX_NESTING:
            raise _Unparsed("nested too deeply")
        body = self._list(frozenset())
        if self.next() != ("op", ")"):
            raise _Unparsed("unterminated substitution")
        self.nesting -= 1
        word.subs.append(body)
        word.parts.append(("unknown", quoted))

    def _backtick(self, word: _Word, mode: str, quoted: bool) -> None:
        s, j, out = self.s, self.i + 1, []
        while j < len(s) and s[j] != "`":
            if s[j] == "\\" and j + 1 < len(s) and (
                    s[j + 1] in "$`\\" or (mode == "dq" and s[j + 1] == '"')):
                out.append(s[j + 1])
                j += 2
                continue
            out.append(s[j])
            j += 1
        if j >= len(s):
            raise _Unparsed("unterminated backquote")
        self.i = j + 1
        inner = _Bash("".join(out), self.nesting + 1, self.bashisms)
        try:
            word.subs.append(inner.program())
        finally:
            self.sub_arith_names |= inner.arith_names()
        word.parts.append(("unknown", quoted))

    def _heredoc_bodies(self) -> None:
        """Read the bodies of the heredocs opened on the line a newline just ended."""
        pending, self.heredocs = self.heredocs, []
        s = self.s
        for delimiter, strip_tabs, expands, holder in pending:
            lines = []
            while self.i < len(s):
                end = s.find("\n", self.i)
                line = s[self.i:] if end < 0 else s[self.i:end]
                self.i = len(s) if end < 0 else end + 1
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line)
            if expands:  # an unquoted delimiter: `$(...)` in the body runs
                body = _Bash("\n".join(lines), self.nesting + 1, self.bashisms)
                try:
                    body._parts(holder, "heredoc")
                finally:
                    self.sub_arith_names |= body.arith_names()

    # -- grammar -------------------------------------------------------------------

    def program(self) -> list:
        items = self._list(frozenset(), top=True)
        if self.peek()[0] != "eof":
            raise _Unparsed(f"unexpected {self.peek()[1]!r}")
        self.complete = items
        return items

    def _reserved(self) -> str | None:
        tok = self.peek()
        return tok[1].plain() if tok[0] == "word" else None

    def _stops(self, tok: tuple, stops: frozenset) -> bool:
        if tok[0] == "op":
            return tok[1] in _ALWAYS_STOP
        return tok[0] == "word" and tok[1].plain() in stops

    def _skip_newlines(self) -> None:
        while self.peek()[0] == "nl":
            self.next()

    def _expect_op(self, op: str) -> None:
        if self.next() != ("op", op):
            raise _Unparsed(f"expected {op!r}")

    def _expect_word(self, *words: str) -> str:
        self._skip_newlines()
        tok = self.next()
        text = tok[1].plain() if tok[0] == "word" else None
        if text not in words:
            raise _Unparsed(f"expected {' or '.join(words)}")
        return text

    def _list(self, stops: frozenset, top: bool = False) -> list:
        items: list = []
        while True:
            while self.peek()[0] == "nl":
                self.next()
                if top:
                    self.complete = list(items)
            tok = self.peek()
            if tok[0] == "eof" or self._stops(tok, stops):
                return items
            node = self._and_or()
            tok = self.peek()
            if tok in (("op", "&"), ("op", ";")):
                self.next()
                items.append((node, tok[1] == "&"))
                continue
            items.append((node, False))
            if tok[0] == "nl":
                continue
            if not (tok[0] == "eof" or self._stops(tok, stops)):
                raise _Unparsed(f"unexpected {tok[1]!r}")
            return items

    def _and_or(self) -> tuple:
        first, rest = self._pipeline(), []
        while self.peek() in (("op", "&&"), ("op", "||")):
            op = self.next()[1]
            self._skip_newlines()
            rest.append((op, self._pipeline()))
        return ("andor", first, rest)

    def _pipeline(self) -> tuple:
        negate = False
        while True:
            word = self._reserved()
            if word == "!":
                self.next()
                negate = not negate
            elif word == "time":
                self.next()
                if self._reserved() == "-p":
                    self.next()
            else:
                break
        commands = [self._command()]
        while self.peek() in (("op", "|"), ("op", "|&")):
            self.next()
            self._skip_newlines()
            commands.append(self._command())
        return ("pipe", commands, negate)

    def _command(self) -> tuple:
        tok = self.peek()
        word = self._reserved()
        if tok == ("op", "(("):
            node = self._arith_command()
        elif tok == ("op", "("):
            self.next()
            node = ("sub", self._list(frozenset()))
            self._expect_op(")")
        elif word == "{":
            self.next()
            node = ("group", self._list(frozenset({"}"})))
            self._expect_word("}")
        elif word == "if":
            node = self._if()
        elif word in ("while", "until"):
            self.next()
            cond = self._list(frozenset({"do"}))
            self._expect_word("do")
            body = self._list(frozenset({"done"}))
            self._expect_word("done")
            node = ("loop", cond, body, word == "until")
        elif word in ("for", "select"):
            node = self._for()
        elif word == "case":
            node = self._case()
        elif word == "[[":
            node = self._cond()
        elif word == "function":
            node = self._function()
        elif word == "coproc":
            self.next()
            node = ("bg", self._command())
        else:
            return self._simple()
        extra: list = []
        while self.peek()[0] == "io" or (self.peek()[0] == "op" and self.peek()[1] in _REDIRECTS):
            if self.peek()[0] == "io":
                self.next()
            else:
                self._redirect(extra)
        return ("redir", node, extra) if extra else node

    def _arith_command(self) -> tuple:
        self.next()
        save = self.i
        inner = _Word()
        try:
            self._parts(inner, "arith")
        except _ArithIsCommand:
            # `((cmd) && x)`: a subshell whose first command is a subshell.
            self.i = save - 1
            body = self._list(frozenset())
            self._expect_op(")")
            return ("sub", body)
        return ("arith", [inner])

    def _if(self) -> tuple:
        self.next()
        clauses = []
        while True:
            cond = self._list(frozenset({"then"}))
            self._expect_word("then")
            body = self._list(frozenset({"elif", "else", "fi"}))
            clauses.append((cond, body))
            word = self._expect_word("elif", "else", "fi")
            if word == "elif":
                continue
            otherwise = None
            if word == "else":
                otherwise = self._list(frozenset({"fi"}))
                self._expect_word("fi")
            return ("if", clauses, otherwise)

    def _for(self) -> tuple:
        self.next()
        name, words = None, []
        if self.peek() == ("op", "(("):
            self.next()
            inner = _Word()
            self._parts(inner, "arith")
            words = [inner]
        else:
            tok = self.next()
            if tok[0] != "word":
                raise _Unparsed("for without a name")
            name = tok[1].plain()
            self._skip_newlines()
            if self._reserved() == "in":
                self.next()
                while self.peek()[0] == "word":
                    words.append(self.next()[1])
            else:
                words = [_unknown_word()]  # no `in`: it loops over "$@", unknown here
        if self.peek() == ("op", ";"):
            self.next()
        self._skip_newlines()
        if self._reserved() == "{":
            self.next()
            body = self._list(frozenset({"}"}))
            self._expect_word("}")
        else:
            self._expect_word("do")
            body = self._list(frozenset({"done"}))
            self._expect_word("done")
        return ("for", name, words, body)

    def _case(self) -> tuple:
        self.next()
        tok = self.next()
        if tok[0] != "word":
            raise _Unparsed("case without a word")
        subject = tok[1]
        self._expect_word("in")
        arms = []
        while True:
            self._skip_newlines()
            if self._reserved() == "esac":
                self.next()
                return ("case", subject, arms)
            if self.peek() == ("op", "("):
                self.next()
            patterns = []
            while True:
                tok = self.next()
                if tok[0] != "word":
                    raise _Unparsed("case pattern expected")
                patterns.append(tok[1])
                tok = self.next()
                if tok == ("op", ")"):
                    break
                if tok != ("op", "|"):
                    raise _Unparsed("case pattern without )")
            body = self._list(frozenset({"esac"}))
            end = ";;"
            tok = self.peek()
            if tok[0] == "op" and tok[1] in _CASE_ENDS:
                end = self.next()[1]
            elif self._reserved() != "esac":
                raise _Unparsed("case arm without ;;")
            arms.append((patterns, body, end))

    def _cond(self) -> tuple:
        self.next()
        words = []
        while True:
            tok = self.next()
            if tok[0] == "eof":
                raise _Unparsed("[[ without ]]")
            if tok[0] == "word":
                if tok[1].plain() == "]]":
                    return ("cond", words)
                words.append(tok[1])

    def _function(self) -> tuple:
        self.next()
        tok = self.next()
        if tok[0] != "word":
            raise _Unparsed("function without a name")
        if self.peek() == ("op", "("):
            self.next()
            self._expect_op(")")
        self._skip_newlines()
        return ("func", tok[1].plain() or _UNKNOWN, self._command())

    def _simple(self) -> tuple:
        assigns: list = []
        words: list = []
        extra: list = []
        while True:
            tok = self.peek()
            if tok[0] == "word":
                self.next()
                if not words and _ASSIGNMENT.match(tok[1].raw):
                    assigns.append(tok[1])
                    self.assign_at.add(tok[1].start)
                    continue
                words.append(tok[1])
                if len(words) == 1 and not assigns and self.peek() == ("op", "("):
                    self.next()
                    self._expect_op(")")
                    self._skip_newlines()
                    return ("func", tok[1].plain() or _UNKNOWN, self._command())
                continue
            if tok[0] == "io":
                self.next()
                continue
            if tok[0] == "op" and tok[1] in _REDIRECTS:
                self._redirect(extra)
                continue
            break
        if not (assigns or words or extra):
            raise _Unparsed("unexpected end" if tok[0] == "eof" else f"unexpected {tok[1]!r}")
        if words and words[0].plain() in _DECLARATIONS:
            self.assign_at.update(w.start for w in words[1:] if _ASSIGNMENT.match(w.raw))
        return ("simple", assigns, words, extra)

    def _redirect(self, extra: list) -> None:
        op = self.next()[1]
        tok = self.next()
        if tok[0] != "word":
            raise _Unparsed(f"{op} without a target")
        if op in ("<<", "<<-"):
            holder = _Word()
            expands = not any(ch in tok[1].raw for ch in "'\"\\")
            self.heredocs.append((_heredoc_delimiter(tok[1].raw), op == "<<-", expands, holder))
            extra.append(holder)
        else:
            extra.append(tok[1])

#: A mention of a bash name: `$NAME` or `${NAME...` (group 1), else a bare NAME (group 2).
_NAME_MENTION = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)|(?<![\w$])([A-Za-z_][A-Za-z0-9_]*)")
_LET_ARGS = re.compile(r"\blet\s+([^;&|\n]*)")
_GLUED_OPTION = re.compile(r"(?<![\w$])-([A-Za-z]+[A-Za-z0-9_]*)")
_FOR_BEFORE = re.compile(r"\bfor\s+$")


def _untrusted_names(text: str) -> tuple[set[str], dict[int, str]]:
    """Names mentioned in `text` in a way the walk does not model, and every `NAME=`.

    Bash writes variables in many places the walk does not follow (`read X`, `getopts o X`,
    `printf -v X`, `${X:=v}`, `((X=1))`, `let X=1`, `declare -n R=X`, `select X`, `wait -p
    X`), and a write it misses leaves a wrong known value. So instead of listing writers, a
    name is trusted only while every mention of it is one the walk models (`$NAME`,
    `${NAME}`, `for NAME`, an assignment the parser produced); any other mention makes it
    unknown, which fails closed. The second result maps the offset of each `NAME=` and
    `NAME+=` to its name: bash also reads those as arithmetic (`[[ 1 -eq D=0 ]]`, `${x:
    D=0}`, `a[ D=0 ]`, `$[ D=0 ]`), so the walk trusts only those at an offset where the
    parser made an assignment word. The walk keeps the union over every text it reads, so a
    mention in eval text counts too. One pass over the mentions, each judged by a few
    characters around it, keeps this linear in the length of the command.
    """
    assigns: dict[int, str] = {}
    odd: set[str] = set()
    at = text.find("((")
    while at >= 0:  # arithmetic, `((...))` and `$((...))`: an assignment there is not modelled
        # A guess at the end, kept as a floor: the walk adds the parser's own spans.
        end = text.find("))", at + 2)
        end = len(text) if end < 0 else end
        odd.update(_NAME.findall(text, at, end))
        at = text.find("((", end + 2)
    for m in _LET_ARGS.finditer(text):
        odd.update(_NAME.findall(m.group(1)))
    for m in _GLUED_OPTION.finditer(text):  # `printf -vX`: X glued to an option letter
        cluster = m.group(1)
        odd.update(c for c in (cluster[i:] for i in range(1, min(len(cluster), 9)))
                   if _NAME.fullmatch(c))
    for m in _NAME_MENTION.finditer(text):
        start, end = m.span()
        if m.group(1) is not None:
            if text[start + 1] == "{" and not text.startswith("}", end):
                odd.add(m.group(1))  # `${NAME:=v}`, `${NAME/x/y}`: not a plain read
            continue
        name = m.group(2)
        if text.startswith(("=", "+="), end):
            assigns[start] = name
        elif not _FOR_BEFORE.search(text[max(0, start - 12):start]):
            odd.add(name)
    return odd, assigns
