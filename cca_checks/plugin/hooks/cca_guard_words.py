"""The shell word both readers of the commit guard build, and the limits they share.

Part of the commit guard, `cca_pipeline_guard.py`, which loads its parts by path from beside
itself: `cca_guard_bash.py` and `cca_guard_powershell.py` parse a command into words,
`cca_guard_shell.py` expands them, `cca_guard_programs.py` reads what a command line runs,
`cca_guard_paths.py` resolves the directories it names, and `cca_guard_walk.py` walks the parse.
Each part uses the standard library only.
"""

from __future__ import annotations

# --- reading a command the way its shell runs it --------------------------------------
#
# WHY A PARSER. Until 0.17 the guard found a commit with a regex and its directory with
# shlex: two models of bash that disagreed with bash and with each other. `git \` +
# newline + `commit`, `g"i"t commit` and `Git commit` were never seen, `cd -P wt` and
# `pushd wt` were not followed, and shlex read the `#` of `a#b` as a comment. Each patch
# on one model opened a bypass in the other (run 20261120T201246Z parked SEC-001 after
# three repair cycles). So there is one lexer per shell, following that shell's rules
# for continuations, comments, quoting, expansions, heredocs and reserved words, and one
# walk (`_Walk`) over what it parses.
#
# A word is kept as its parts before expansion, so `co''mmit`, `"g"it` and `$X` (with X
# assigned earlier in the command, or PWD, OLDPWD or HOME) expand to what the shell would
# pass. A part whose value cannot be known here (a command substitution's output, an
# unknown variable) expands to `_UNKNOWN`, and a commit in such a place is judged as one.

class _Unparsed(Exception):
    """Text the shell would reject as a syntax error here."""


_MAX_NESTING = 40     # nested substitutions, shells, evals and calls before giving up
_UNKNOWN = "\0"       # stands in for text whose value cannot be known here


class _Word:
    """One shell word: its parts before expansion, and the programs nested in it."""

    __slots__ = ("_parts", "_chunks", "_quoted", "subs", "raw", "start")

    def __init__(self):
        self._parts: list[tuple] = []  # ("lit", text, quoted) ("var", name, quoted)
        #                                ("unknown", quoted) ("tilde", user)
        # The literal being built, kept as chunks: one character at a time, joining as it
        # grows would make a long string quadratic to read.
        self._chunks: list[str] = []
        self._quoted = False
        self.subs: list[list] = []    # command substitutions, walked in a subshell
        self.raw = ""
        self.start = -1               # offset of `raw` in the parsed text

    @property
    def parts(self) -> list[tuple]:
        if self._chunks:
            self._parts.append(("lit", "".join(self._chunks), self._quoted))
            self._chunks = []
        return self._parts

    def empty(self) -> bool:
        return not self._parts and not self._chunks

    def lit(self, text: str, quoted: bool) -> None:
        if self._chunks and self._quoted != quoted:
            self.parts  # noqa: B018 (closes the open literal)
        if not self._chunks and self._parts and self._parts[-1][0] == "lit" \
                and self._parts[-1][2] == quoted:
            self._chunks.append(self._parts.pop()[1])
        self._chunks.append(text)
        self._quoted = quoted

    def plain(self) -> str | None:
        """The text of a word that is one unquoted literal, which is how reserved words look."""
        if len(self.parts) == 1 and self.parts[0][0] == "lit" and not self.parts[0][2]:
            return self.parts[0][1]
        return None


def _unknown_word() -> _Word:
    word = _Word()
    word.parts.append(("unknown", False))
    return word
