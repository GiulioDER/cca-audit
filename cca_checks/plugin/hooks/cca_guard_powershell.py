"""How the commit guard reads PowerShell: its parser and the separator check.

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
_unknown_word = _words._unknown_word
_Unparsed = _words._Unparsed
_Word = _words._Word

_PS_SINGLE = "'\u2018\u2019\u201a\u201b"
_PS_DOUBLE = '"\u201c\u201d\u201e'
_PS_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "e": "\x1b", "f": "\f", "n": "\n", "r": "\r",
               "t": "\t", "v": "\v"}
_PS_WORD_END = " \t\r\n;|&(){}<>"
_PS_REDIRECT = re.compile(r"[1-6*]?>>?(?:&[1-6])?|<")
_PS_VAR = re.compile(r"(?:(?:global|local|script|private|using|env):)?[A-Za-z0-9_?]+", re.I)
_PS_HERE_OPEN = re.compile(r"@(['\"])[ \t]*\r?\n")


def _ps_key(name: str) -> str:
    """The walk's key for a PowerShell variable: `$env:X` is the environment's `X`."""
    scope, colon, rest = name.partition(":")
    if colon and scope.lower() == "env":
        return rest
    if colon:
        name = rest
    low = name.lower()
    return {"pwd": "PWD", "home": "HOME"}.get(low, "$" + low)


class _Pwsh:
    """A flat PowerShell reader: statements, `&&`/`||`, pipelines, and the words of commands.

    Parenthesised and `$(...)` groups are walked as run; script blocks `{...}` as maybe run,
    since whether `if`, `foreach` or `&` runs them is not modelled. PowerShell parses a
    whole script before running any of it, so a malformed one runs nothing (`complete` is
    empty).
    """

    def __init__(self, text: str, nesting: int = 0):
        if nesting > _MAX_NESTING:
            raise _Unparsed("nested too deeply")
        # PowerShell ends a statement at a lone CR as well as at LF and CRLF.
        self.s = text.replace("\r\n", "\n").replace("\r", "\n")
        self.i = 0
        self.nesting = nesting
        self.complete: list = []

    def program(self) -> list:
        return self._statements(None)

    def _skip(self, newlines: bool) -> None:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t\r" or (newlines and c in "\n;"):
                self.i += 1
            elif s.startswith("`\r\n", self.i):
                self.i += 3
            elif s.startswith("`\n", self.i):
                self.i += 2
            elif s.startswith("<#", self.i):
                end = s.find("#>", self.i + 2)
                if end < 0:
                    raise _Unparsed("unterminated block comment")
                self.i = end + 2
            elif c == "#":
                end = s.find("\n", self.i)
                self.i = len(s) if end < 0 else end
            else:
                break

    def _statements(self, close: str | None) -> list:
        items: list = []
        while True:
            self._skip(newlines=True)
            if self.i >= len(self.s):
                if close:
                    raise _Unparsed(f"missing {close!r}")
                return items
            c = self.s[self.i]
            if c == close:
                self.i += 1
                return items
            if c in ")}":
                raise _Unparsed(f"unexpected {c!r}")
            chain = self._chain()
            self._skip(newlines=False)
            background = self.s.startswith("&", self.i) and not self.s.startswith("&&", self.i)
            if background:
                self.i += 1
            items.append((chain, background))

    def _chain(self) -> tuple:
        first, rest = self._pipeline(), []
        while True:
            self._skip(newlines=False)
            op = self.s[self.i:self.i + 2]
            if op not in ("&&", "||"):
                return ("andor", first, rest)
            self.i += 2
            self._skip(newlines=True)
            rest.append((op, self._pipeline()))

    def _pipeline(self) -> tuple:
        commands = [self._command()]
        while True:
            self._skip(newlines=False)
            if self.s[self.i:self.i + 1] != "|" or self.s.startswith("||", self.i):
                break
            self.i += 1
            self._skip(newlines=True)
            commands.append(self._command())
        # A PowerShell pipeline runs in one session, so a Set-Location in it persists.
        return ("pipe", commands if len(commands) == 1 else [("seq", commands)], False)

    def _command(self) -> tuple:
        s = self.s
        words: list = []
        blocks: list = []
        self._skip(newlines=False)
        start = self.i
        called = False
        if s.startswith("&", self.i) and not s.startswith("&&", self.i):
            self.i += 1  # the call operator: `& git commit`
            called = True
        elif s.startswith(". ", self.i):
            self.i += 1  # dot-sourcing
        while True:
            self._skip(newlines=False)
            if self.i >= len(s):
                break
            c = s[self.i]
            if c in ";\n)}|&":
                break
            stop_parsing = s[self.i + 3:self.i + 4] in ("", " ", "\t", "\r", "\n")
            if s.startswith("--%", self.i) and stop_parsing:
                end = s.find("\n", self.i)
                end = len(s) if end < 0 else end
                for piece in s[self.i + 3:end].split():
                    word = _Word()
                    word.lit(piece, True)
                    words.append(word)
                self.i = end
                continue
            if c in "<>*" or (c in "123456" and s[self.i + 1:self.i + 2] == ">"):
                match = _PS_REDIRECT.match(s, self.i)
                if match:
                    self.i = match.end()
                    if "&" not in match.group(0):
                        self._skip(newlines=False)
                        if self.i < len(s) and s[self.i] not in ";\n)}|&":
                            self._word()
                    continue
            if c == "(" or s.startswith(("$(", "@("), self.i):
                self.i += 1 if c == "(" else 2
                blocks.append(("group", self._statements(")")))
                words.append(_unknown_word())
                continue
            if c == "{" or s.startswith("@{", self.i):
                self.i += 1 if c == "{" else 2
                blocks.append(("maybe", self._statements("}")))
                words.append(_unknown_word())
                continue
            words.append(self._word())
        if self.i == start and not words:
            raise _Unparsed(f"unexpected {s[self.i:self.i + 1]!r}")
        return ("ps", words, blocks, called)

    def _word(self) -> _Word:
        s = self.s
        word = _Word()
        start = self.i
        while self.i < len(s):
            c = s[self.i]
            if c in _PS_WORD_END:
                break
            if c == "`":
                nxt = s[self.i + 1:self.i + 2]
                if nxt in ("", "\n", "\r"):
                    break
                word.lit(nxt, True)
                self.i += 2
                continue
            opening = _PS_HERE_OPEN.match(s, self.i) if c == "@" and word.empty() else None
            if opening is not None:
                self._here_string(word, opening)
                continue
            if c in _PS_SINGLE:
                self._single(word)
                continue
            if c in _PS_DOUBLE:
                self.i += 1
                word.lit("", True)
                self._expandable(word, closing=True)
                continue
            if c == "$":
                self._dollar(word, quoted=False)
                continue
            splat = _PS_VAR.match(s, self.i + 1) if c == "@" and word.empty() else None
            if splat is not None:  # `@args` passes the array's elements, unknown here
                word.parts.append(("unknown", False))
                self.i = splat.end()
                continue
            word.lit(c, False)
            self.i += 1
        if self.i == start:
            raise _Unparsed(f"unexpected {s[self.i:self.i + 1]!r}")
        return word

    def _single(self, word: _Word) -> None:
        s, out = self.s, []
        self.i += 1
        while self.i < len(s):
            c = s[self.i]
            if c in _PS_SINGLE:
                if s[self.i + 1:self.i + 2] and s[self.i + 1] in _PS_SINGLE:
                    out.append("'")
                    self.i += 2
                    continue
                self.i += 1
                word.lit("".join(out), True)
                return
            out.append(c)
            self.i += 1
        raise _Unparsed("unterminated single quote")

    def _expandable(self, word: _Word, closing: bool) -> None:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if closing and c in _PS_DOUBLE:
                if s[self.i + 1:self.i + 2] and s[self.i + 1] in _PS_DOUBLE:
                    word.lit('"', True)
                    self.i += 2
                    continue
                self.i += 1
                return
            if c == "`" and self.i + 1 < len(s):
                nxt = s[self.i + 1]
                word.lit(_PS_ESCAPES.get(nxt, nxt), True)
                self.i += 2
                continue
            if c == "$":
                self._dollar(word, quoted=True)
                continue
            word.lit(c, True)
            self.i += 1
        if closing:
            raise _Unparsed("unterminated double quote")

    def _here_string(self, word: _Word, opening: re.Match) -> None:
        quote = opening.group(1)
        closing = re.compile(r"^" + re.escape(quote) + "@", re.M).search(self.s, opening.end())
        if closing is None:
            raise _Unparsed("unterminated here-string")
        body = self.s[opening.end():closing.start()].removesuffix("\n").removesuffix("\r")
        self.i = closing.end()
        if quote == "'":
            word.lit(body, True)
        else:
            _Pwsh(body, self.nesting + 1)._expandable(word, closing=False)

    def _dollar(self, word: _Word, quoted: bool) -> None:
        s = self.s
        nxt = s[self.i + 1:self.i + 2]
        if nxt == "(":
            self.i += 2
            word.subs.append(self._statements(")"))
            word.parts.append(("unknown", quoted))
            return
        if nxt == "{":
            end = s.find("}", self.i + 2)
            if end < 0:
                raise _Unparsed("unterminated ${")
            word.parts.append(("var", _ps_key(s[self.i + 2:end]), quoted))
            self.i = end + 1
            return
        match = _PS_VAR.match(s, self.i + 1)
        if match:
            word.parts.append(("var", _ps_key(match.group(0)), quoted))
            self.i = match.end()
            return
        if nxt and nxt in "_$^":
            word.parts.append(("unknown", quoted))
            self.i += 2
            return
        word.lit("$", quoted)
        self.i += 1


_PS_ASSIGN_OPS = ("??=", "+=", "-=", "*=", "/=", "%=", "=")  # longest first


def _split_ps_operator(words: list) -> list:
    """`words` with an assignment operator glued to the variable or the value split out.

    `$x+='y'` is one word and `$x +='y'` two, yet PowerShell reads both as `$x += 'y'`.
    """
    def split(word: _Word, at: int) -> list | None:
        """[op word, rest word] when `word.parts[at]` starts with an operator, else None."""
        parts = word.parts
        if at >= len(parts) or parts[at][0] != "lit" or parts[at][2]:
            return None
        text = parts[at][1]
        op = next((o for o in _PS_ASSIGN_OPS if text.startswith(o)), None)
        if op is None:
            return None
        op_word, rest = _Word(), _Word()
        op_word.lit(op, False)
        if text[len(op):]:
            rest.lit(text[len(op):], False)
        rest.parts.extend(parts[at + 1:])
        return [op_word] + ([rest] if not rest.empty() else [])

    first = words[0].parts
    if len(first) >= 2:  # `$x+='y'`, `$x+= 'y'`
        pieces = split(words[0], 1)
        if pieces is not None:
            var = _Word()
            var.parts.append(first[0])
            return [var, *pieces, *words[1:]]
    if len(first) == 1 and len(words) >= 2 and words[1].plain() not in _PS_ASSIGN_OPS:
        pieces = split(words[1], 0)  # `$x +='y'`
        if pieces is not None:
            return [words[0], *pieces, *words[2:]]
    return words


def ps_chained_with(command: str) -> str | None:
    """`chained_with` for a PowerShell command, read by the PowerShell reader, not as bash.

    Bash rules misread PowerShell both ways: a backslash is literal there (so `y\\; git
    commit` is two statements) and a backtick escapes. A lone command is one statement
    with no `&&`/`||`, no pipeline, and no `( )`, `$( )` or `{ }` group or `$( )` inside a
    string, any of which can run an edit in the same command. A command the reader cannot
    parse is not shown lone.
    """
    try:
        items = _Pwsh(command).program()
    except _Unparsed:
        return "a command the guard could not parse"
    if not items:
        return None
    if len(items) > 1:
        return "statement separator"
    chain, background = items[0]
    if background:
        return "&"
    _, pipeline, rest = chain
    if rest:
        return rest[0][0]
    commands = pipeline[1]
    if len(commands) != 1 or commands[0][0] != "ps":
        return "|"
    _, words, blocks, _ = commands[0]
    if blocks or any(word.subs for word in words):
        return "a ( ), $( ) or { } group"
    return None
