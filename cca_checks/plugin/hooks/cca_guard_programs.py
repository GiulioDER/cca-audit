"""What a command line runs: a `git commit`, a program behind `env`, a shell's script.

Loaded by path from beside `cca_pipeline_guard.py`; the standard library only.
"""

from __future__ import annotations

import base64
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


_paths = _load_part("cca_guard_paths")
_join = _paths._join

#: git global options that take their value as the next word.
_GIT_VALUE_OPTIONS = frozenset({
    "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env",
})

_POSIX_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "mksh", "ash"})
_SHELL_VALUE_OPTIONS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_PWSH_VALUE_OPTIONS = ("executionpolicy", "configurationname", "outputformat", "inputformat",
                       "windowstyle", "version", "settingsfile", "psconsolefile",
                       "custompipename", "configurationfile")


def _program(field: tuple[str, bool]) -> str | None:
    """A command word's program name as a case-insensitive file system resolves it."""
    text, unknown = field
    if unknown:
        return None
    name = re.split(r"[\\/]", text.rstrip("\r"))[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


#: GNU env's long options, for its getopt_long rules: any unambiguous prefix names one.
_ENV_LONG = ("ignore-environment", "null", "unset", "chdir", "split-string", "block-signal",
             "default-signal", "ignore-signal", "list-signal-handling", "debug", "help",
             "version")
_ENV_LONG_VALUE = frozenset({"unset", "chdir", "split-string"})


def _envs_before(names: list) -> list:
    """For each field, the index of the last `env` before it (None if none), in one pass.

    Searching back from each field instead made a command quadratic in its words.
    """
    out, last = [], None
    for index, name in enumerate(names):
        out.append(last)
        if name == "env":
            last = index
    return out


def _env_long(fields: list, i: int, end: int, base: pathlib.Path | None,
              expand) -> tuple[int, str | None] | None:
    """env's long option at `fields[i]`: the index after it and its `--chdir` operand (None
    for any other option). None when env's directory cannot be known from it."""
    name, eq, value = fields[i][0][2:].partition("=")
    matches = [o for o in _ENV_LONG if o.startswith(name)]
    option = name if name in _ENV_LONG else (matches[0] if len(matches) == 1 else None)
    if option is None:
        return None
    if option in _ENV_LONG_VALUE and not eq:
        if i + 1 >= end:
            return None
        field = expand(fields[i + 1], base) if option == "chdir" else fields[i + 1]
        value, i = field[0], i + 1
        if field[1]:
            return None
    return i + 1, value if option == "chdir" else None


def _env_short(fields: list, i: int, end: int, base: pathlib.Path | None,
               expand) -> tuple[int, str | None] | None:
    """`_env_long` for a cluster of short options, where `-C` is `--chdir`."""
    letters = fields[i][0][1:]
    for at, letter in enumerate(letters):
        if letter in "i0v":
            continue
        if letter not in "uCS":
            return None
        value = letters[at + 1:]
        if not value:
            if i + 1 >= end:
                return None
            field = expand(fields[i + 1], base) if letter == "C" else fields[i + 1]
            if field[1]:
                return None
            value, i = field[0], i + 1
        return i + 1, value if letter == "C" else None
    return i + 1, None


def _env_directory(fields: list, directory: pathlib.Path | None, end: int,
                   envs: list, expand) -> pathlib.Path | None:
    """`directory` for `fields[end]` after the last `env` before it, parsed as GNU env does.

    `envs` is `_envs_before` of the fields. An option env has but this reader does not
    know, or an ambiguous abbreviation, makes the directory unknown (None). `expand` is
    `_Walk._expand`, for a `-C` operand that bash expands as a pathname.
    """
    start = envs[end]
    if start is None:
        return directory
    base = directory  # bash expands every word of the command where it starts
    i = start + 1
    while i < end:
        text, unknown = fields[i]
        if unknown:
            return None
        if text == "--" or not text.startswith("-") or text == "-":
            if "=" in text or text in ("-", "--"):
                i += 1  # an assignment, `-` (same as -i) or the end of the options
                continue
            break  # the command env runs
        read = _env_long if text.startswith("--") else _env_short
        option = read(fields, i, end, base, expand)
        if option is None:
            return None
        i, operand = option
        if operand is not None:
            directory = _join(directory, (operand, False))
    return directory


def _git_commit(fields: list, directory: pathlib.Path | None,
                names: list, expand) -> tuple[bool, pathlib.Path | None]:
    """(True, its directory) when `fields` run `git commit`; the directory is None if unknown.

    Any field naming git counts, not only the first, so `sudo git commit`, `xargs git
    commit` and `time git commit` are seen. A program name that cannot be known followed
    by `commit` counts too, and so does a real git whose options or subcommand cannot be.
    So does a git given `-c alias.<x>=...` or `-c help.autocorrect=...`, since either can
    turn the subcommand it runs into a commit. `names` is `_program` of each field, and
    `expand` is `_Walk._expand`, for a `-C` operand that bash expands as a pathname.
    """
    envs = _envs_before(names)
    for index, field in enumerate(fields):
        real = names[index] == "git"
        if not (real or field[1]):
            continue
        joins = []  # `-C` values

        def here(index=index, joins=joins):
            # Only once a commit is found: parsing env's options for every field instead
            # made a command quadratic in its words.
            place = _env_directory(fields, directory, index, envs, expand)
            for value in joins:
                place = _join(place, expand(value, directory))
            return place

        i = index + 1
        while i < len(fields):
            text, unknown = fields[i]
            if unknown and real:
                return True, None
            if text == "-C" and i + 1 < len(fields):
                joins.append(fields[i + 1])
                i += 2
            elif text == "-c" and real and i + 1 < len(fields) and \
                    fields[i + 1][0].lower().startswith(("alias.", "help.autocorrect")):
                return True, here()
            elif text in _GIT_VALUE_OPTIONS:
                i += 2
            elif text.startswith("-"):
                i += 1
            else:
                break
        if i < len(fields) and not fields[i][1] and fields[i][0].rstrip("\r").lower() == "commit":
            return True, here()
    return False, None


def _shell_script(args: list) -> tuple[str, bool] | None:
    """The script of `bash -c <script>`: the first operand after an option holding `c`."""
    i, command = 0, False
    while i < len(args):
        text, unknown = args[i]
        if unknown:
            return None
        if text in _SHELL_VALUE_OPTIONS:
            i += 2
            continue
        if text == "--":
            i += 1
            break
        if text.startswith("--"):
            i += 1
            continue
        if len(text) > 1 and text[0] in "-+":
            command = command or (text[0] == "-" and "c" in text[1:])
            i += 1
            continue
        break
    return args[i] if command and i < len(args) else None


def _pwsh_script(args: list, legacy: bool) -> tuple[tuple[str, bool] | None, tuple | None]:
    """(script, working directory field) of a `pwsh`/`powershell` command line."""
    workdir = None
    i = 0
    while i < len(args):
        text, unknown = args[i]
        if unknown:
            return None, workdir
        low = text.lower()
        if len(low) > 1 and low[0] in "-/":
            name = low[1:]
            rest = args[i + 1:]
            if name == "c" or (len(name) >= 3 and "command".startswith(name)):
                return (" ".join(t for t, _ in rest), any(u for _, u in rest)), workdir
            if name in ("e", "ec") or (len(name) >= 3 and "encodedcommand".startswith(name)):
                if not rest or rest[0][1]:
                    return None, workdir
                try:
                    script = base64.b64decode(rest[0][0]).decode("utf-16-le")
                except (ValueError, UnicodeDecodeError):
                    return None, workdir
                return (script, False), workdir
            if name in ("f", "file"):
                return None, workdir
            if name == "wd" or (len(name) >= 2 and "workingdirectory".startswith(name)):
                workdir = args[i + 1] if rest else None
                i += 2
                continue
            if any(len(name) >= 2 and full.startswith(name) for full in _PWSH_VALUE_OPTIONS):
                i += 2
                continue
            i += 1
            continue
        if legacy:  # Windows PowerShell reads a bare operand as -Command; pwsh as -File
            rest = args[i:]
            return (" ".join(t for t, _ in rest), any(u for _, u in rest)), workdir
        return None, workdir
    return None, workdir
