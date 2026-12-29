"""Which commit each fix of a queue starts from, with a remote whose default branch moves."""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import _git as git
from test_fix_runs import closed_audit, commit_fix, entry, start_fix

from cca_checks import fix_queue, landing, queue_steps, run_close, run_start
from cca_checks import pipeline_state as ps

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
FILES = {"F-1": "app.py", "F-2": "other.py", "F-3": "app.py"}


class Origin:
    """The remote of `repo`, and a second clone in which other people merge and commit."""

    def __init__(self, repo: pathlib.Path, folder: pathlib.Path):
        self.repo, self.clone = repo, folder / "clone"
        # A path `remote_repo` reads as the GitHub repository owner/name, and git can fetch.
        self.bare = folder / "github.com" / "owner" / "name.git"
        self.bare.parent.mkdir(parents=True)
        git(folder, "init", "-q", "--bare", "-b", "master", self.bare.as_posix())
        git(repo, "branch", "-M", "master")
        git(repo, "remote", "add", "origin", self.bare.as_posix())
        git(repo, "push", "-q", "origin", "master")
        git(repo, "fetch", "-q", "origin")
        git(folder, "clone", "-q", self.bare.as_posix(), str(self.clone))

    def merge(self, branch: str) -> str:
        """Merge a fix's branch into the default branch, as its pull request would."""
        git(self.clone, "fetch", "-q", self.repo.as_posix(), branch)
        git(self.clone, *IDENTITY, "merge", "-q", "--no-ff", "-m", f"merge {branch}", "FETCH_HEAD")
        return self._push()

    def commit(self, name: str, text: str) -> str:
        (self.clone / name).write_text(text, encoding="utf-8")
        git(self.clone, "add", "-A")
        git(self.clone, *IDENTITY, "commit", "-qm", f"change {name}")
        return self._push()

    def rewrite(self) -> str:
        """Replace the whole history of the default branch with one new commit."""
        root = git(self.clone, *IDENTITY, "commit-tree", "HEAD^{tree}", "-m", "rewritten")
        git(self.clone, "reset", "-q", "--hard", root)
        return self._push()

    def _push(self) -> str:
        git(self.clone, "push", "-q", "--force", "origin", "master")
        return git(self.clone, "rev-parse", "HEAD")


@pytest.fixture
def repo(git_repo, monkeypatch):
    """A checkout in which every fix may be published. F-2 is a finding in other.py."""
    (git_repo / "other.py").write_text("y = 1\n", encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-qm", "other")
    monkeypatch.setattr(landing, "_may_push", lambda root, run: True)
    return git_repo


@pytest.fixture
def origin(repo, tmp_path_factory) -> Origin:
    return Origin(repo, tmp_path_factory.mktemp("remote"))


def audit(repo, count=2, **start) -> str:
    """A closed audit whose findings are in the files of `FILES`; returns the audited commit."""
    closed_audit(repo, ["P2"] * count, **start)
    stored = repo / ".claude" / "audits" / "runs" / "audit" / "L2.json"
    rows = [{**row, "file": FILES[row["id"]]} for row in json.loads(stored.read_bytes())]
    stored.write_text(json.dumps(rows), encoding="utf-8")
    return git(repo, "rev-parse", "HEAD")


def fixed(repo, finding="F-1") -> str:
    """The branch of `finding`, fixed in app.py and committed."""
    start_fix(repo, finding)
    commit_fix(repo, finding)
    return entry(repo, finding)["branch"]


def to_pr(repo, finding: str, number: int) -> None:
    fix_queue.move(repo, "audit", finding, "pr_open", pr=number)


def github(**states):
    """`gh`, answering `pr view <n>` with the state given for n<n>."""
    return lambda args: json.dumps({"state": states[f"n{args[2]}"]})


@pytest.mark.parametrize("finding, owed", [("F-3", True), ("F-2", False)])
def test_a_fix_starts_from_the_default_branch_that_holds_the_merged_one(repo, origin, finding,
                                                                        owed):
    """The finding in the file the merged fix changed is judged again; the other is not.

    Red 2026-12-29: against 9b9aa76 the start commit was the audited one in both cases; with
    `_same_file` returning True, the F-3 case carried L2.5; with it returning False, no fix run
    got past L4.
    """
    audited = audit(repo, 3)
    branch = fixed(repo)
    to_pr(repo, "F-1", 1)
    merged = origin.merge(branch)
    if finding == "F-3":
        queue_steps.skip(repo, "F-2", "later")
    state = start_fix(repo, finding)
    assert merged != audited and state.start_commit == merged
    assert entry(repo, finding)["base"] == merged
    assert ("L2.5" not in state.layers) is owed


def test_the_first_fix_starts_from_the_current_default_branch_too(repo, origin):
    """Red 2026-12-29: against 9b9aa76, and with the fetch in `_base_of` removed, the start commit was
    the audited one.
    """
    audit(repo)
    moved = origin.commit("third.py", "z = 1\n")
    assert start_fix(repo).start_commit == moved


def test_a_failed_fetch_is_said_and_the_last_known_state_is_used(repo, origin, capsys):
    """Red 2026-12-29: with the `print` of the note in `_base_of` disabled, stderr was empty.
    """
    audited = audit(repo)
    origin.bare.rename(origin.bare.with_name("gone.git"))
    assert start_fix(repo).start_commit == audited
    assert "origin could not be fetched, so its last known state was used" in capsys.readouterr().err


@pytest.mark.parametrize("first", [True, False])
def test_a_default_branch_that_lost_the_audited_commit_is_refused(repo, origin, first):
    """At the first fix of a queue and at a later one, with nothing changed by the refusal.

    Red 2026-12-29: with the `is_ancestor` check in `_base_of` disabled, both cases DID NOT RAISE;
    with the landing stored before `_base_of` runs, the first case left a changed queue file.
    """
    audited = audit(repo)
    if not first:
        fixed(repo)
    finding = "F-1" if first else "F-2"
    origin.rewrite()
    before = fix_queue.path(repo, "audit").read_bytes(), git(repo, "branch", "--show-current")
    with pytest.raises(ps.RecordRefused, match=f"no longer holds the audited commit {audited[:12]}"):
        start_fix(repo, finding)
    assert before == (fix_queue.path(repo, "audit").read_bytes(),
                      git(repo, "branch", "--show-current"))
    assert not ps.state_path(repo).exists()


def test_without_a_default_branch_fixes_start_from_the_commit_the_queue_stored(repo):
    """Red 2026-12-29: with `_base_of` returning HEAD when there is no default branch, F-2 started
    from the fix of F-1.
    """
    git(repo, "branch", "-M", "work")
    audited = audit(repo)
    fixed(repo)
    assert start_fix(repo, "F-2").start_commit == audited


def test_a_queue_that_publishes_nothing_follows_a_merge_made_by_hand(repo, capsys):
    """No remote: the default branch is the local one, which only the user moves.

    Red 2026-12-29: against 9b9aa76, F-3 started from the audited commit; with the origin check in
    `landing.fetch` disabled, a failed fetch was reported.
    """
    git(repo, "branch", "-M", "master")
    audited = audit(repo, 3, no_pr=True)
    branch = fixed(repo)
    state = start_fix(repo, "F-2")
    assert state.start_commit == audited
    run_close.abort("later", root=repo)
    git(repo, "switch", "-q", "master")
    git(repo, "merge", "-q", "--no-ff", "-m", "by hand", branch)
    by_hand = git(repo, "rev-parse", "HEAD")
    assert start_fix(repo, "F-3").start_commit == by_hand
    assert "fetched" not in capsys.readouterr().err


def test_fixes_that_are_commits_on_the_audited_branch_ignore_the_default_one(repo, origin,
                                                                             monkeypatch):
    """Red 2026-12-29: with `open_run` calling `_base_of` for either landing, the fetch was called.
    """
    git(repo, "switch", "-qc", "feature")
    (repo / "app.py").write_text("x = 1\nfeature = 1\n", encoding="utf-8")
    git(repo, "commit", "-qam", "feature")
    audit(repo)
    origin.commit("third.py", "z = 1\n")
    monkeypatch.setattr(landing, "fetch", lambda root: pytest.fail("nothing to fetch for"))
    start_fix(repo)
    first = commit_fix(repo, "F-1")
    assert start_fix(repo, "F-2").start_commit == first
    assert git(repo, "branch", "--show-current") == "feature"


def test_an_open_pull_request_is_not_in_the_base_and_a_rebuild_follows_its_merge(repo, origin):
    """The fix waits for the open pull request, and is built again once that has merged, from the
    default branch as it is when the second build starts.

    Red 2026-12-29: against 9b9aa76, the second build started from the base its check had stored,
    not from the commit pushed after it.
    """
    audited = audit(repo, 3)
    first = fixed(repo)
    to_pr(repo, "F-1", 1)
    queue_steps.skip(repo, "F-2", "later")
    assert start_fix(repo, "F-3").start_commit == audited
    commit_fix(repo, "F-3")
    found = queue_steps.check(repo, "F-3", untested="none here", run=github(n1="OPEN"))
    assert (found["status"], found["against"]) == ("waiting", [1])
    merged = origin.merge(first)
    found = queue_steps.check(repo, "F-3", untested="none here", run=github(n1="MERGED"))
    assert (found["status"], entry(repo, "F-3")["rebuilt"]) == ("pending", True)
    after = origin.commit("third.py", "z = 1\n")
    state = run_start.start("", "FIX", parent="audit", finding="F-3", run_id="again", root=repo)
    assert merged != after and state.start_commit == after
    assert "L2.5" not in state.layers


def test_a_second_build_the_default_branch_overtakes_is_blocked(repo, origin):
    """Red 2026-12-29: with `rebuilt` ignored in `queue_steps._check`, the second build was `pending`.
    """
    audit(repo)
    for run, status in (("one", "pending"), ("two", "blocked")):
        run_start.start("", "FIX", parent="audit", finding="F-1", run_id=run, root=repo)
        app = repo / "app.py"
        app.write_text(app.read_text(encoding="utf-8") + f"# fix {run}\n", encoding="utf-8")
        git(repo, "commit", "-qam", run)
        ps.state_path(repo).unlink()
        fix_queue.move(repo, "audit", "F-1", "committed", commit=git(repo, "rev-parse", "HEAD"))
        origin.commit("app.py", f"theirs = '{run}'\n")
        found = queue_steps.check(repo, "F-1", untested="none here", run=github())
        assert found["status"] == status


def test_a_try_that_left_nothing_gives_its_branch_to_the_next_one(repo, origin):
    """Red 2026-12-29: with `enter_branch` reusing a branch only when it is at `base`, the branch was
    `cca/audit/F-1-2`; with the branch switched to and not moved, the start commit was the old one.
    """
    audit(repo)
    start_fix(repo)
    run_close.abort("later", root=repo)
    git(repo, "switch", "-q", "master")
    moved = origin.commit("third.py", "z = 1\n")
    fix_queue.move(repo, "audit", "F-1", "pending")
    state = run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=repo)
    assert (state.start_commit, entry(repo)["branch"]) == (moved, "cca/audit/F-1")
    assert git(repo, "rev-parse", "cca/audit/F-1") == moved


def old_entry(finding: str, status: str, **fields) -> dict:
    return {"id": finding, "priority": "P2", "status": status, "fix_run": None, "branch": None,
            "base": None, "commit": None, "pr": None, "waits_for": [], "reason": "",
            "attempts": [], "retried": False, "rebuilt": False, "test_cmds": [], "verdict": "",
            **fields}


def test_a_queue_written_by_0_22_0_carries_on_from_the_current_default_branch(repo, origin):
    """The file is spelled out here, as 0.22.0 wrote it: one fix merged, one open, one waiting
    for it, one to be built again from the base stored for it, and one not started.

    Red 2026-12-29: with `_base_of` returning the base stored for the entry, or else the queue's,
    as 0.22.0 did, F-1 started from the stored one.
    """
    audited = audit(repo, 3)

    def built(finding: str, name: str) -> dict:
        branch = f"cca/audit/{finding}"
        git(repo, "switch", "-qc", branch, audited)
        file = repo / name
        file.write_text(file.read_text(encoding="utf-8") + f"# {finding}\n", encoding="utf-8")
        git(repo, "commit", "-qam", finding)
        return {"fix_run": f"fix-{finding}", "branch": branch, "base": audited,
                "commit": git(repo, "rev-parse", "HEAD"), "verdict": "APPROVED"}

    merged, opened = built("A-1", "app.py"), built("A-2", "other.py")
    waiting, again = built("A-3", "other.py"), built("F-1", "app.py")
    git(repo, "switch", "-q", "master")
    stored_base = origin.merge(merged["branch"])
    git(repo, "fetch", "-q", "origin")  # as the check that stored it had done
    fix_queue.path(repo, "audit").write_text(json.dumps({
        "schema": 1, "run_id": "audit", "audited": audited, "landing": "pr", "base": audited,
        "start_branch": "master", "local_only": False, "no_pr": False, "owner_session": None,
        "stop_refusals": 0, "stop_logged": False, "stopped": None,
        "paused": {"at": "2026-12-29T20:00:00Z", "reason": "wait for 0.22.1"},
        "entries": [
            old_entry("A-1", "pr_open", pr=1, **merged),
            old_entry("A-2", "pr_open", pr=2, **opened),
            old_entry("A-3", "waiting", waits_for=[2], reason="conflicts in other.py", **waiting),
            old_entry("F-1", "pending", rebuilt=True, reason="conflicts in app.py",
                      **{**again, "base": stored_base}),
            old_entry("F-2", "pending"),
        ]}, indent=1) + "\n", encoding="utf-8")
    now = origin.commit("third.py", "z = 1\n")

    queue_steps.resume(repo)
    state = start_fix(repo)
    assert (state.start_commit, entry(repo)["branch"]) == (now, "cca/audit/F-1-2")
    assert "L2.5" not in state.layers
    run_close.abort("only the start is of interest", root=repo)
    state = start_fix(repo, "F-2")
    assert state.start_commit == now and "L2.5" in state.layers
    run_close.abort("only the start is of interest", root=repo)
    pulls = github(n1="MERGED", n2="OPEN")
    found = queue_steps.check(repo, "A-3", untested="none here", run=pulls)
    assert (found["status"], found["against"]) == ("waiting", [2])
    origin.merge(opened["branch"])
    pulls = github(n1="MERGED", n2="MERGED")
    found = queue_steps.check(repo, "A-3", untested="none here", run=pulls)
    assert found["status"] == "pending"
