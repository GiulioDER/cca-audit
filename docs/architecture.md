# Layers

Every module of `cca_checks` has a rank. **A module imports its own rank or a lower one, never a
higher one, and no imports form a cycle.** `scripts/check_layers.py` enforces the rule and
`tests/test_architecture_layers.py` runs it in CI. The rank of each module is in
[architecture_layers.toml](architecture_layers.toml).

| Rank | Layer | Holds |
|---|---|---|
| 0 | Foundation | settings, the claim schema, tool lookup, the installer and pure parsers |
| 1 | Checkers | the modules that settle a claim with a real tool, and what they share |
| 2 | Languages | one backend per language, and the registry that picks the backend for a file |
| 3 | Bug ledger | the ledger of the bugs CCA fixed: its rows, its files, and what is derived from them |
| 4 | Run state | what an audit run has recorded, and what outlives it |
| 5 | Run steps | the work of one pipeline step, which reads and writes the run state |
| 6 | Command lines | argument parsing and output for the commands a user or an agent runs |
| none | Standalone | the hooks and the opencode gate |

## What the check counts

- **An import inside a function counts.** Moving an import into a function hides a cycle until the
  first call; the two modules still depend on each other. An import under `TYPE_CHECKING` counts
  too.
- **A cycle is refused inside one rank as well.** The rank check alone would let two modules of the
  same layer import each other.
- **A module without a rank fails,** so each new file is placed on purpose.
- **A standalone module imports the standard library only.** The hooks run by path in projects where
  `cca_checks` is not installed, so an import of it would break there. The package does not import
  them either: it loads them by path.

The commit guard is `cca_pipeline_guard.py` and the `cca_guard_*.py` parts beside it. The entry file
reads the payload, finds the runs and refuses; the parts read the command. They load each other by
path, so the check does not see their order, which runs one way:

| Part | Holds | Loads |
|---|---|---|
| `cca_guard_words` | the shell word, and the limits the readers share | nothing |
| `cca_guard_paths` | the directory a word names, pathname expansion included | nothing |
| `cca_guard_bash` | the bash parser and the scan for separators | words |
| `cca_guard_powershell` | the PowerShell reader and its check for separators | words |
| `cca_guard_programs` | what a command line runs: `git commit`, `env`, a nested shell | paths |
| `cca_guard_shell` | the variables of the walked shell, and what a word expands to | words, bash, paths |
| `cca_guard_walk` | the walk over the parse, which finds the directory of each commit | all of the above |

A part that is missing or cannot load makes the guard refuse, while a run is open, every command
it cannot show to be harmless. `tests/test_pipeline_guard.py` tests the parts through the entry file,
and `tests/test_guard_parts.py` what happens without one. A new part is named `cca_guard_*.py`,
which ships it, and added to `HOOK_FILES` in `cca_checks/plugin/installer.py`.

The check reads import statements, so it does not see:

- an import built from a string, or a file loaded by path;
- a submodule reached as an attribute of a package (`from . import bugs`, then `bugs.store`) or
  through `from . import *`;
- one script under `plugin/tools/` importing another by its bare name;
- Python running a package's `__init__.py` before its submodule.

Do not use any of them to get around the rule: import the module you need by its own name.

## Why

A module that imports only downward can be read, tested and audited with the layers below it and
nothing else. A cycle removes that: its modules are one unit, however many files they fill.

## Placing a new module

1. Take the lowest rank whose description fits what the module does.
2. Add its name to that layer in `docs/architecture_layers.toml` and run
   `python scripts/check_layers.py`.
3. If the check refuses an import, move the shared code down to a module both sides may import, or
   let the caller pass in what the lower module needs. Raising the rank until the check passes is
   not a fix: a rank changes only when its description no longer fits the module, and the pull
   request says why.

## Exceptions

Five imports in `pipeline_state` still point up, and they close the one remaining cycle. They are
listed under `[exceptions]` in the TOML file. The list may only shrink: the test refuses a new entry,
and an entry whose import is gone fails until it is deleted.
