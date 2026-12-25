"""A fix is merged with the default branch and the other open fixes before it is published."""

from __future__ import annotations

import sys

import pytest
from conftest import _git

from cca_checks import landing, merge_check

READS = "import pathlib; "


def fix(repo, finding: str, files: dict[str, str], *, pr: int | None = None, base="base",
        cmds=()) -> dict:
    """A queue entry for a fix that writes `files` on a branch of its own from `base`."""
    branch = f"cca/audit/{finding}"
    _git(repo, "switch", "-q", "-c", branch, base)
    commit = change(repo, files)
    _git(repo, "switch", "-q", "master")
    return {"id": finding, "branch": branch, "commit": commit, "pr": pr, "test_cmds": list(cmds)}


def change(repo, files: dict[str, str]) -> str:
    for name, text in files.items():
        (repo / name).write_bytes(text.encode("utf-8"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(git_repo):
    _git(git_repo, "branch", "-M", "master")
    change(git_repo, {"app.py": "a = 1\nb = 1\nc = 1\nd = 1\ne = 1\n", "other.py": "z = 1\n",
                      "CHANGELOG.md": "# Changes\n\n## Next\n\n## 1.0\n",
                      "NOTES.md": "# Notes\n\n## Next\n\n## 1.0\n"})
    _git(git_repo, "tag", "base")
    return git_repo


def try_merge(repo, entry, others=(), base="base", **over):
    """`try_merge`, and proof that it left the checkout as it found it."""
    found = merge_check.try_merge(repo, entry, list(others), base, **over)
    assert landing.current_branch(repo) == "master"
    assert landing.uncommitted(repo) == []
    return found


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


FIRST = "a = 2\nb = 1\nc = 1\nd = 1\ne = 1\n"
SAME_LINE = "a = 3\nb = 1\nc = 1\nd = 1\ne = 1\n"
LAST = "a = 1\nb = 1\nc = 1\nd = 1\ne = 2\n"
PASSES = python("")


def test_two_fixes_of_different_lines_are_clean(repo):
    both = python(READS + "t = pathlib.Path('app.py').read_text(); "
                          "assert 'a = 2' in t and 'e = 2' in t")
    other = fix(repo, "F-1", {"app.py": FIRST}, pr=7)
    entry = fix(repo, "F-2", {"app.py": LAST}, cmds=[both])
    found = try_merge(repo, entry, [other])
    assert (found.verdict, found.against) == ("clean", [])
    assert _git(repo, "rev-parse", entry["branch"]) == entry["commit"]


def test_a_real_conflict_names_the_pull_request(repo):
    harmless = fix(repo, "F-0", {"other.py": "z = 2\n"}, pr=6)
    other = fix(repo, "F-1", {"app.py": FIRST}, pr=7)
    entry = fix(repo, "F-2", {"app.py": SAME_LINE}, cmds=[PASSES])
    found = try_merge(repo, entry, [harmless, other])
    assert (found.verdict, found.against, found.files) == ("conflict", [7], ["app.py"])


def test_a_conflict_with_the_default_branch_names_no_pull_request(repo):
    other = fix(repo, "F-1", {"other.py": "z = 2\n"}, pr=7)
    entry = fix(repo, "F-2", {"app.py": SAME_LINE}, cmds=[PASSES])
    change(repo, {"app.py": FIRST})
    found = try_merge(repo, entry, [other], base="master")
    assert (found.verdict, found.against, found.files) == ("conflict", [], ["app.py"])


@pytest.mark.parametrize("name, verdict", [("CHANGELOG.md", "clean"), ("NOTES.md", "conflict")])
def test_only_a_changelog_keeps_both_entries(repo, name, verdict):
    title = "Changes" if name == "CHANGELOG.md" else "Notes"
    has_both = python(READS + f"t = pathlib.Path('{name}').read_text(); "
                              "assert 'one' in t and 'two' in t and '<<<' not in t")
    text = f"# {title}\n\n## Next\n\n- %s\n\n## 1.0\n"
    other = fix(repo, "F-1", {name: text % "one"}, pr=7)
    entry = fix(repo, "F-2", {name: text % "two"}, cmds=[has_both])
    assert try_merge(repo, entry, [other]).verdict == verdict


def test_a_deleted_changelog_is_a_conflict(repo):
    entry = fix(repo, "F-1", {"CHANGELOG.md": "# Changes\n\n## Next\n\n- one\n\n## 1.0\n"},
                cmds=[PASSES])
    _git(repo, "rm", "-q", "CHANGELOG.md")
    _git(repo, "commit", "-qm", "no changelog")
    found = try_merge(repo, entry, base="master")
    assert (found.verdict, found.files) == ("conflict", ["CHANGELOG.md"])


def test_fixes_that_break_each_other_are_red(repo):
    apart = python(READS + "assert not ('a = 2' in pathlib.Path('app.py').read_text() and "
                           "'z = 2' in pathlib.Path('other.py').read_text()), 'both changed'")
    other = fix(repo, "F-1", {"app.py": FIRST}, pr=7, cmds=[apart])
    entry = fix(repo, "F-2", {"other.py": "z = 2\n"}, cmds=[PASSES])
    found = try_merge(repo, entry, [other])
    assert (found.verdict, found.against) == ("red", [7])
    assert "both changed" in found.note


def test_a_fix_the_default_branch_broke_names_no_pull_request(repo):
    needs_a_1 = python(READS + "assert 'a = 1' in pathlib.Path('app.py').read_text()")
    other = fix(repo, "F-1", {"NOTES.md": "# other\n"}, pr=7)
    entry = fix(repo, "F-2", {"other.py": "z = 2\n"}, cmds=[needs_a_1])
    change(repo, {"app.py": FIRST})
    found = try_merge(repo, entry, [other], base="master")
    assert (found.verdict, found.against) == ("red", [])


def test_commands_that_cannot_run_leave_it_untested(repo):
    entry = fix(repo, "F-1", {"app.py": FIRST}, cmds=[["no-such-program-here", "-q"]])
    found = try_merge(repo, entry)
    assert found.verdict == "untested"
    assert "did not run" in found.note and "no-such-program-here was not found" in found.note
    told = try_merge(repo, {**entry, "test_cmds": [python("raise SystemExit(1)")]},
                     untested="needs a database")
    assert (told.verdict, "needs a database" in told.note) == ("untested", True)
    assert try_merge(repo, {**entry, "test_cmds": []}).verdict == "untested"


def test_a_test_that_never_ends_leaves_it_untested(repo):
    entry = fix(repo, "F-1", {"app.py": FIRST}, cmds=[python("import time; time.sleep(60)")])
    found = try_merge(repo, entry, timeout=1)
    assert found.verdict == "untested" and "TimeoutExpired" in found.note


def test_an_open_fix_that_no_longer_merges_is_left_out(repo):
    other = fix(repo, "F-1", {"app.py": SAME_LINE}, pr=7)
    entry = fix(repo, "F-2", {"other.py": "z = 2\n"}, cmds=[PASSES])
    change(repo, {"app.py": FIRST})
    found = try_merge(repo, entry, [other], base="master")
    assert found.verdict == "clean" and "left out #7, which conflicts in app.py" in found.note


def test_the_checkout_is_restored_after_a_crash(repo, monkeypatch):
    entry = fix(repo, "F-1", {"app.py": FIRST}, cmds=[PASSES])

    def crash(root, commands, timeout):
        (repo / "app.py").write_text("a test left this\n", encoding="utf-8")
        raise KeyboardInterrupt

    monkeypatch.setattr(merge_check, "_run", crash)
    with pytest.raises(KeyboardInterrupt):
        merge_check.try_merge(repo, entry, [], "base")
    assert landing.current_branch(repo) == "master"
    assert landing.uncommitted(repo) == []
    assert not (repo / ".git" / "MERGE_HEAD").exists()


def test_uncommitted_work_is_never_thrown_away(repo):
    entry = fix(repo, "F-1", {"app.py": FIRST}, cmds=[PASSES])
    (repo / "app.py").write_text("mine\n", encoding="utf-8")
    with pytest.raises(landing.LandingError, match="uncommitted changes"):
        merge_check.try_merge(repo, entry, [], "base")
    assert (repo / "app.py").read_text(encoding="utf-8") == "mine\n"


def test_merging_the_default_branch_changes_the_branch_or_leaves_it(repo):
    added = "# Changes\n\n## Next\n\n- %s\n\n## 1.0\n"
    entry = fix(repo, "F-1", {"CHANGELOG.md": added % "one"})
    stuck = fix(repo, "F-2", {"app.py": SAME_LINE})
    change(repo, {"CHANGELOG.md": added % "two", "app.py": FIRST})
    assert merge_check.merge_default(repo, entry["branch"], "master") == []
    merged = _git(repo, "show", f"{entry['branch']}:CHANGELOG.md")
    assert "- one" in merged and "- two" in merged
    assert merge_check.merge_default(repo, stuck["branch"], "master") == ["app.py"]
    assert _git(repo, "rev-parse", stuck["branch"]) == stuck["commit"]
