"""`domains` computes Step 0.5's flags, so two runs on the same files dispatch the same domain
auditors. Four hunts of one unchanged file, with the flags judged by the orchestrator,
dispatched the STAKES scope in three runs and not in the fourth (recall-lab, 2026-12-07)."""

import json
import pathlib
import subprocess

from cca_checks import __main__ as cli
from cca_checks.domains import FLAGS, detect

ROOT = pathlib.Path(__file__).resolve().parent.parent
PIPELINE = (ROOT / "cca_checks/plugin/commands/audit-fix.md").read_text(encoding="utf-8")


def _write(repo: pathlib.Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _commit(repo: pathlib.Path) -> None:
    for args in (["add", "-A"], ["commit", "-q", "-m", "c"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _set(result: dict) -> set[str]:
    return {flag for flag in FLAGS if result[flag]}


def test_a_hunt_sets_a_content_flag_from_a_word_anywhere_in_the_file(git_repo):
    """A file named for nothing risky that settles money sets RUN_STAKES from its text.

    Red 2026-12-07: mutation `"RUN_STAKES": (STAKES_WORDS,)` became `"RUN_STAKES": ()` in
    `_CONTENT`; failed at `assert _set(result) == {"RUN_STAKES"}` (an empty set).
    """
    _write(git_repo, "engine.py", "x = 1\n\n\ndef settle(book):\n    return book\n")
    result = detect(git_repo, ["engine.py"])
    assert _set(result) == {"RUN_STAKES"}
    assert result["hits"]["RUN_STAKES"] == ["engine.py file line 4: 'settle'"]


def test_path_patterns_set_flags_whatever_the_file_says(git_repo):
    """A billing path is high stakes and numeric; a requirements file is a dependency and a
    deploy input.

    Red 2026-12-07: mutation `"RUN_NUM": HIGH_STAKES_PATHS` became `"RUN_NUM": ()` in `_PATHS`;
    failed at `assert _set(result) == {...}` (RUN_NUM missing).
    """
    _write(git_repo, "billing/report.py", "x = 1\n")
    _write(git_repo, "requirements.txt", "requests\n")
    result = detect(git_repo, ["billing/report.py", "requirements.txt"])
    assert _set(result) == {"RUN_STAKES", "RUN_NUM", "RUN_DEP", "RUN_DEPLOY"}
    assert "billing/report.py: path matches *billing*" in result["hits"]["RUN_STAKES"]


def test_tenant_and_identity_code_sets_runstakes(git_repo):
    """Code that binds an object to a tenant or identity dispatches STAKES, a second auditor
    beside security for a dropped tenant check (recall-lab seeded runs, 2026-12-07).

    Red 2026-12-07: mutation `ACCESS_WORDS` dropped from `_CONTENT["RUN_STAKES"]`; failed at
    `assert _set(result) == {"RUN_STAKES"}` (an empty set).
    """
    _write(git_repo, "plan.py", "def bind(leg, mapping):\n    return mapping[leg.tenant_id]\n")
    result = detect(git_repo, ["plan.py"])
    assert _set(result) == {"RUN_STAKES"}
    assert result["hits"]["RUN_STAKES"] == ["plan.py file line 2: 'tenant_id'"]


def test_identity_alone_is_not_access_control(git_repo):
    """An embedder's identity is not a principal, so the word alone sets no flag.

    Red 2026-12-07: mutation `identit(?:y|ies)|` added back to `ACCESS_WORDS`; failed at
    `assert _set(...) == set()` (`{'RUN_STAKES'}`).
    """
    _write(git_repo, "embed.py", "def key(model):\n    return model.identity\n")
    assert _set(detect(git_repo, ["embed.py"])) == set()


def test_the_stakes_scope_checks_tenant_binding_where_it_is_made():
    """Agent 7 is told to check a tenant or identity binding at the place it is made.

    Red 2026-12-07: run against master `a33fd0d` audit-fix.md; failed at
    `assert "Tenant and identity binding" in agent7`.
    """
    agent7 = PIPELINE.split("#### Agent 7", 1)[1].split("#### Agent 8", 1)[0]
    assert "Tenant and identity binding" in agent7
    assert "not only\n         by today's caller" in agent7.replace("\r\n", "\n")


def test_a_neutral_file_sets_no_flag(git_repo):
    """The negative control: a path and text that match nothing set nothing."""
    _write(git_repo, "plan.py", "def resolve(route):\n    return route.name\n")
    assert _set(detect(git_repo, ["plan.py"])) == set()


def test_a_database_client_import_sets_rundat(git_repo):
    """A file that imports a database client is a data path, as Step 0.5 says.

    Red 2026-12-07: mutation `"RUN_DAT": (DAT_WORDS, DB_CLIENT)` became
    `"RUN_DAT": (DAT_WORDS,)` in `_CONTENT`; failed at `assert _set(...) == {"RUN_DAT"}`.
    """
    _write(git_repo, "store.py", "import psycopg\n\n\ndef rows(conn):\n    return conn\n")
    assert _set(detect(git_repo, ["store.py"])) == {"RUN_DAT"}


def test_a_diff_run_reads_the_diff_not_the_whole_file(git_repo):
    """With --diff, a risky word far from the change does not set its flag; the changed line does.

    Red 2026-12-07: mutation in `_texts`, the diff branch read each changed file whole
    (`(root / path).read_text(...)` instead of `_git(root, "diff", diff, "--", path)`); failed at
    `assert _set(result) == {"RUN_NUM"}` (RUN_STAKES also set, from line 1).
    """
    lines = ["def refund(x):", "    return x"] + [f"a{i} = {i}" for i in range(20)]
    _write(git_repo, "calc.py", "\n".join(lines) + "\n")
    _commit(git_repo)
    lines[-1] = "price = 2"
    _write(git_repo, "calc.py", "\n".join(lines) + "\n")
    result = detect(git_repo, ["calc.py"], diff="HEAD")
    assert _set(result) == {"RUN_NUM"}
    assert result["source"] == "diff HEAD"


def test_a_diff_run_reads_an_untracked_file_whole(git_repo):
    """`git diff HEAD` shows no untracked file, so a new file is read in full.

    Red 2026-12-07: mutation deleted the `ls-files --others` loop in `_texts`; failed at
    `assert _set(result) == {"RUN_DAT"}` (an empty set).
    """
    _write(git_repo, "new.py", "SQL = 'CREATE TABLE t (id int)'\n")
    result = detect(git_repo, [], diff="HEAD")
    assert _set(result) == {"RUN_DAT"}
    assert result["files"] == ["new.py"]


def test_a_diff_run_keeps_a_path_with_a_space_whole(git_repo):
    """A changed file whose path holds a space is scanned under its own name, not as two.

    Red 2026-12-07: baseline dd608ed (`.split()` on `git diff --name-only` and `git ls-files`
    output in `_texts`); failed at `assert result["files"] == [...]`.
    """
    _write(git_repo, "old file.py", "x = 1\n")
    _commit(git_repo)
    _write(git_repo, "old file.py", "price = 1\n")
    result = detect(git_repo, [], diff="HEAD")
    assert result["files"] == ["old file.py"]
    _write(git_repo, "third file.py", "x = 1\n")
    result = detect(git_repo, [], diff="HEAD")
    assert result["files"] == ["old file.py", "third file.py"]
    assert _set(result) == {"RUN_NUM"}


def test_the_cli_prints_the_flags_and_refuses_no_input(git_repo, capsys, monkeypatch):
    """`python -m cca_checks domains` prints the flags as JSON, and exits 2 with an `error`
    when it is given nothing to scan."""
    monkeypatch.chdir(git_repo)
    _write(git_repo, "engine.py", "settle = 1\n")
    assert cli.main(["domains", "engine.py"]) == 0
    assert json.loads(capsys.readouterr().out)["RUN_STAKES"] is True
    assert cli.main(["domains"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_step_0_5_takes_the_flags_from_the_command():
    """Step 0.5 runs `domains` for the flags and lets the orchestrator raise one only with a
    reason in the report, never clear one.

    Red 2026-12-07: baseline origin/master 1362640 audit-fix.md (the flags judged from lists in
    the prompt); failed at `assert "python -m cca_checks domains" in step`.
    """
    step = PIPELINE[PIPELINE.find("**Domain detection"):PIPELINE.find("## Step 0.6")]
    assert "python -m cca_checks domains" in step
    assert "Never clear a flag it set" in step
    assert "domains raised: RUN_<X>" in step
