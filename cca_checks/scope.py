"""Which language a file is written in, and which lines enclose a claim in it.

`pyright_check` and `semgrep_check` ask for the enclosing span before deciding whether a
tool's silence covers the claim's neighbourhood, and the language backends answer the same
question for their own files. Both sit above this module, so the extensions and the span
functions live here and each side imports them.
"""

import ast

from . import treesitter as ts

#: Every extension a language backend covers. A backend takes its `extensions` from here, so
#: `language_of` and `languages.resolve` cannot disagree about a file.
EXTENSIONS: dict[str, frozenset[str]] = {
    "python": frozenset({".py"}),
    "rust": frozenset({".rs"}),
    "typescript": frozenset({".ts", ".tsx", ".mts", ".cts"}),
}

#: Node types that own a parameter list and a body. `closure_expression` is included
#: because an async block or a spawned closure is exactly where an injected clock
#: gets dropped, and omitting it would widen every span inside one to the whole
#: enclosing function -- see `treesitter.enclosing_span` on why a wide span
#: over-refutes.
RUST_FUNCTION_TYPES = frozenset({"function_item", "closure_expression"})

#: Node types that open a function scope. Arrow functions and methods are included
#: because most TypeScript is written with them, and a missing type would fall back
#: to the whole file, which is the wide answer.
TYPESCRIPT_FUNCTION_TYPES = frozenset({
    "function_declaration", "function_expression", "arrow_function",
    "method_definition", "generator_function_declaration", "generator_function",
})


def extension_of(path: str) -> str:
    """Lower-cased extension including the dot, or "" when there is none.

    Deliberately not `os.path.splitext` at each call site: the lower-casing has to
    match `languages._index`'s validation exactly, and a call site that forgot it would fail to
    resolve `Handler.PY` and escalate a Python claim for no reason.
    """
    _, _, ext = path.rpartition(".")
    return f".{ext.lower()}" if ext and ext != path else ""


def language_of(path: str) -> str | None:
    """The language of `path` by its extension, or None when no backend covers it."""
    extension = extension_of(path)
    return next((name for name, known in EXTENSIONS.items() if extension in known), None)


def enclosing_span(path: str, line_1based: int) -> tuple[int, int]:
    """1-indexed inclusive line span of the innermost function containing the line.

    Raises `LookupError` when no backend covers the file. Callers already wrap this
    in a bare `except` and escalate, which is the correct handling: a span we cannot
    compute must NOT silently widen to the whole file, because a whole-file span
    makes a refutation rest on silence across code the claim never referred to.
    """
    language = language_of(path)
    if language == "python":
        return python_enclosing_span(path, line_1based)
    if language == "rust":
        return rust_enclosing_span(path, line_1based)
    if language == "typescript":
        return typescript_enclosing_span(path, line_1based)
    raise LookupError(
        f"no deterministic backend covers {path!r}; its enclosing scope cannot "
        f"be determined")


def rust_enclosing_span(path: str, line_1based: int) -> tuple[int, int]:
    return ts.enclosing_span(path, line_1based, "rust", RUST_FUNCTION_TYPES)


def grammar_for(path: str) -> str:
    """`.tsx` needs the tsx grammar: plain TypeScript parses `<div>` as a cast."""
    return "tsx" if path.lower().endswith(".tsx") else "typescript"


def typescript_enclosing_span(path: str, line_1based: int) -> tuple[int, int]:
    return ts.enclosing_span(path, line_1based, grammar_for(path), TYPESCRIPT_FUNCTION_TYPES)


def python_enclosing_span(path: str, line_1based: int) -> tuple[int, int]:
    """The Python implementation. Falls back to the whole module at module level.

    Scoped to the function because a blindness diagnostic fires on the `def` (the
    untyped parameter), not on the access that dereferences it -- and, for taint,
    because a sink call may sit on a different line than the expression an auditor
    flagged.
    """
    # utf-8-sig, not utf-8: a leading BOM is legal in Python source (and is what
    # many Windows editors write), but a plain utf-8 read leaves U+FEFF in the text
    # and ast.parse raises SyntaxError on it. That failure is caught upstream and
    # degrades every scope-dependent check on the file to UNCERTAIN, so the whole
    # deterministic layer goes dark on a file it should have handled.
    with open(path, encoding="utf-8-sig") as fh:
        src = fh.read()
    tree = ast.parse(src)
    best: tuple[int, int] | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            end = getattr(node, "end_lineno", None) or node.lineno
            if node.lineno <= line_1based <= end:
                if best is None or node.lineno > best[0]:
                    best = (node.lineno, end)
    if best is not None:
        return best
    return (1, max(1, src.count("\n") + 1))
