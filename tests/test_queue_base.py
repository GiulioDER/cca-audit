"""Which commit each fix of a queue starts from, with a remote whose default branch moves."""

from __future__ import annotations

import http.server
import json
import pathlib
import subprocess
import sys
import threading
import time
import types

import pytest
from conftest import _git as git
from test_fix_runs import closed_audit, commit_fix, entry, start_fix, through_l26

from cca_checks import fix_queue, landing, queue_steps, run_close, run_start
from cca_checks import pipeline_state as ps
from cca_checks.bugs import github as bugs_github

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
FILES = {"F-1": "app.py", "F-2": "other.py", "F-3": "app.py"}
#: As it is before `repo` replaces it.
MAY_PUSH = landing._may_push


class Origin:
    """The remote of `repo`, and a second clone in which other people merge and commit."""

    def __init__(self, repo: pathlib.Path, folder: pathlib.Path, default: str = "master"):
        self.repo, self.clone, self.default = repo, folder / "clone", default
        # A path `remote_repo` reads as the GitHub repository owner/name, and git can fetch.
        self.bare = folder / "github.com" / "owner" / "name.git"
        self.bare.parent.mkdir(parents=True)
        git(folder, "init", "-q", "--bare", "-b", default, self.bare.as_posix())
        git(repo, "branch", "-M", default)
        git(repo, "remote", "add", "origin", self.bare.as_posix())
        git(repo, "push", "-q", "origin", default)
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
        git(self.clone, "push", "-q", "--force", "origin", self.default)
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
    Red 2026-12-30: with `once_held` returning False, both were refused for another reason; without `--run` in
    `_stop_command`, the second start did not match.
    """
    audited = audit(repo)
    if not first:
        fixed(repo)
    finding = "F-1" if first else "F-2"
    origin.rewrite()
    before = fix_queue.path(repo, "audit").read_bytes(), git(repo, "branch", "--show-current")
    with pytest.raises(ps.RecordRefused, match=f"once held {audited[:12]} and no longer does"):
        start_fix(repo, finding)
    with pytest.raises(ps.RecordRefused, match="queue stop --run audit --reason"):
        start_fix(repo, finding)
    assert before == (fix_queue.path(repo, "audit").read_bytes(),
                      git(repo, "branch", "--show-current"))
    assert not ps.state_path(repo).exists()


def test_without_a_default_branch_fixes_start_from_the_commit_the_queue_stored(repo):
    """Red 2026-12-29: with `_base_of` returning HEAD when there is no default branch, F-2 started
    from the fix of F-1. Red 2026-12-30: the same, now that the queue is one that publishes nothing.
    """
    git(repo, "branch", "-M", "work")
    audited = audit(repo, no_pr=True)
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
    start_fix(repo)
    monkeypatch.setattr(landing, "fetch", lambda root: pytest.fail("nothing to fetch for"))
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


def test_a_try_that_left_nothing_keeps_its_branch_and_the_next_one_gets_another(repo, origin):
    """The next try starts from the default branch as it is then, on the next free name.

    Red 2026-12-29 against 541dbca: the branch was `cca/audit/F-1`.
    """
    audited = audit(repo)
    start_fix(repo)
    run_close.abort("later", root=repo)
    git(repo, "switch", "-q", "master")
    moved = origin.commit("third.py", "z = 1\n")
    fix_queue.move(repo, "audit", "F-1", "pending")
    state = run_start.start("", "FIX", parent="audit", finding="F-1", run_id="again", root=repo)
    assert (state.start_commit, entry(repo)["branch"]) == (moved, "cca/audit/F-1-2")
    assert git(repo, "rev-parse", "cca/audit/F-1") == audited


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


# --- where the fixes land, in a clone that is behind or does not know its default branch ---------


@pytest.fixture
def develop(repo, tmp_path_factory) -> Origin:
    """A remote whose default branch is `develop`, a name this clone has never been told."""
    made = Origin(repo, tmp_path_factory.mktemp("remote"), "develop")
    for ref in git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes").splitlines():
        git(repo, "update-ref", "--no-deref", "-d", ref)
    return made


def own_commit(repo) -> None:
    (repo / "app.py").write_text("x = 1\nown = 1\n", encoding="utf-8")
    git(repo, "commit", "-qam", "own")


def landed(repo, by: str) -> str:
    """How the fixes land, decided by the first fix of a queue or by the start of a deferred run."""
    if by == "queue":
        audit(repo)
        start_fix(repo)
        return fix_queue.required(repo, "audit")["landing"]
    through_l26(repo, ["P3"], run_id="parent", no_fix=True)
    run_close.close(root=repo)
    state = run_start.start("STANDARD", "DEFERRED", parent="parent", run_id="second", root=repo)
    assert state.landing is not None
    return state.landing["kind"]


def stored(repo, audited: str, start_branch: str | None, *entries: dict) -> None:
    """A queue file whose landing was already decided, spelled out as 0.22.0 and 0.22.1 wrote it."""
    fix_queue.path(repo, "audit").write_text(json.dumps({
        "schema": 1, "run_id": "audit", "audited": audited, "landing": "pr", "base": audited,
        "start_branch": start_branch, "local_only": False, "no_pr": False, "owner_session": None,
        "stop_refusals": 0, "stop_logged": False, "stopped": None, "paused": None,
        "entries": list(entries)}, indent=1) + "\n", encoding="utf-8")


@pytest.mark.parametrize("by", ["queue", "deferred"])
@pytest.mark.parametrize("narrow", [False, True])
def test_a_branchs_own_changes_land_on_it_in_a_clone_that_did_not_know_the_default(
        repo, develop, by, narrow):
    """`narrow` is a clone made to fetch one branch only, as `git clone --single-branch` makes it.

    Red 2026-12-30: against cf63c76, and with origin not asked for its default, all four landed as
    "pr"; with `landing_of_deferred` calling `landing.decide` itself, the deferred ones did; with a
    fetch that names no branch, the narrow ones did.
    """
    git(repo, "switch", "-qc", "feature")
    git(repo, "branch", "-qD", "develop")
    if narrow:
        git(repo, "push", "-q", "origin", "feature")
        git(repo, "config", "remote.origin.fetch",
            "+refs/heads/feature:refs/remotes/origin/feature")
    own_commit(repo)
    assert landed(repo, by) == "commit"


@pytest.mark.parametrize("by", ["queue", "deferred"])
def test_unpushed_commits_on_a_default_branch_the_clone_did_not_know_are_refused(repo, develop, by):
    """Red 2026-12-30: against cf63c76 both cases DID NOT RAISE."""
    own_commit(repo)
    with pytest.raises(ps.RecordRefused, match="develop is the default branch and holds commits"):
        landed(repo, by)


@pytest.mark.parametrize("by", ["queue", "deferred"])
def test_no_landing_that_publishes_is_decided_on_an_origin_nobody_can_ask(repo, develop, by):
    """Red 2026-12-30: against cf63c76, and with that refusal in `_decide` disabled, both cases DID
    NOT RAISE. Since `_base_of` refuses as well, only the deferred one does with it disabled.
    """
    develop.bare.rename(develop.bare.with_name("gone.git"))
    with pytest.raises(ps.RecordRefused, match="git remote set-head origin <name>"):
        landed(repo, by)


def test_an_origin_nobody_can_ask_does_not_stop_a_queue_that_publishes_nothing(repo, develop,
                                                                               capsys):
    """Red 2026-12-30: with `local_only` ignored by that refusal in `_decide`, the start was refused.
    """
    develop.bare.rename(develop.bare.with_name("gone.git"))
    audited = audit(repo, no_pr=True)
    assert start_fix(repo).start_commit == audited
    assert "origin could not be fetched" in capsys.readouterr().err


@pytest.mark.parametrize("first", [
    (), (old_entry("P3", "committed", priority="P3", fix_run="audit", verdict="APPROVED",
                   branch="cca/audit/P3"),)], ids=["audit", "deferred"])
def test_a_stored_landing_whose_default_branch_never_held_the_audit_carries_on(
        repo, develop, capsys, first):
    """It was decided before the clone knew `develop`: the fixes got branches of their own although
    the audited commit is on `feature` alone. They keep them.

    Red 2026-12-30: against cf63c76 the note was missing; with `once_held` ignored in
    `_refuse_rewritten`, both starts were refused as rewritten.
    """
    git(repo, "switch", "-qc", "feature")
    own_commit(repo)
    audited = audit(repo)
    stored(repo, audited, "feature", *first, old_entry("F-1", "pending"),
           old_entry("F-2", "pending"))
    develop.commit("third.py", "z = 1\n")
    assert start_fix(repo).start_commit == audited
    said = capsys.readouterr().err
    assert f"does not hold the audited commit {audited[:12]}" in said
    assert "pull request" not in said and "rewritten" not in said
    commit_fix(repo, "F-1")
    assert start_fix(repo, "F-2").start_commit == audited


@pytest.mark.parametrize("start_branch", ["develop", None])
def test_a_stored_landing_never_publishes_what_the_default_branch_here_is_ahead_by(
        repo, develop, capsys, start_branch):
    """Refused with its real cause, and possible as soon as nothing is to be published.

    Red 2026-12-30: with the refusal in `_base_of` disabled, DID NOT RAISE; with `local_only`
    ignored there, the start with `no_pr` was refused. Against 9a3b73e the case None DID NOT RAISE;
    with the refusal naming `branch` alone, it said "None was checked out".
    """
    own_commit(repo)
    audited = audit(repo)
    if start_branch is None:
        git(repo, "switch", "-q", "--detach")
    stored(repo, audited, start_branch, old_entry("F-1", "pending"))
    before = fix_queue.path(repo, "audit").read_bytes()
    with pytest.raises(ps.RecordRefused, match="every pull request would carry them") as refused:
        start_fix(repo)
    assert "rewritten" not in str(refused.value)
    assert "None" not in str(refused.value)
    assert "queue stop --run audit --reason" in str(refused.value)
    assert fix_queue.path(repo, "audit").read_bytes() == before
    capsys.readouterr()
    assert start_fix(repo, no_pr=True).start_commit == audited
    assert "pull request" not in capsys.readouterr().err


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("kind", ["new", "stored", "deferred"])
def test_a_rewrite_something_else_fetched_first_is_refused_all_the_same(repo, origin, kind, fresh):
    """An editor or `queue check` may fetch before the fix does. The queue is on a branch without
    commits of its own, which the rewrite would otherwise make look like feature work. A `fresh`
    clone has no log of the default branch until the fetch that brings the rewrite.

    Red 2026-12-30: against cf63c76 the new queue DID NOT RAISE; with `landing.once_held` returning
    False none of them did, and without its value at `since` the fresh ones did not.
    """
    if fresh:
        (repo / ".git" / "logs" / "refs" / "remotes" / "origin" / "master").unlink()
    git(repo, "switch", "-qc", "same")
    audited = audit(repo)
    if kind != "new":
        p3 = [old_entry("P3", "committed", priority="P3")] if kind == "deferred" else []
        stored(repo, audited, "same", *p3, old_entry("F-1", "pending"))
    origin.rewrite()
    git(repo, "fetch", "-q", "origin")
    for _ in range(2):
        with pytest.raises(ps.RecordRefused, match="its history was rewritten"):
            start_fix(repo)


def audited_after_a_rewrite(repo, origin) -> None:
    """A closed audit, on the branch `same`, of a commit the default branch lost before it."""
    git(repo, "switch", "-qc", "same")
    origin.rewrite()
    git(repo, "fetch", "-q", "origin")
    audit(repo)
    summary = repo / ".claude" / "audits" / "runs" / "audit" / "summary.json"
    told = json.loads(summary.read_bytes())
    assert "2020" < told["started_utc"] <= told["completed_utc"]
    summary.write_text(json.dumps({**told, "started_utc": "2090-01-01T00:00:00Z"}), encoding="utf-8")


def test_a_commit_the_default_branch_lost_before_the_audit_is_a_branchs_own(repo, origin):
    """What the refusal of a rewrite asks for, another audit, must not be refused again.

    Red 2026-12-30: with every entry of the log counted, whatever its time, the start was refused;
    without `started_utc` in the summary, KeyError in `audited_after_a_rewrite`.
    """
    audited_after_a_rewrite(repo, origin)
    start_fix(repo)
    assert fix_queue.required(repo, "audit")["landing"] == "commit"


def test_a_long_log_of_the_default_branch_is_asked_about_at_once(repo, origin, monkeypatch):
    """Values that share history with the commit are asked about in groups, not one process per value:
    a long log that fits in one group takes as many processes as a short one. A value git has lost
    does not hide what the others hold.

    Red 2026-12-30: against b161d27, 37 processes for the long log and 7 for the short one; with
    `rev-list --max-count=1 <commit> ^<value>...` in place of `merge-base`, the commit under the
    dated ones was not held; with only the first group asked about, not every value was; with the
    `except` branch only passing, the commit in the group of the lost value was not held.
    """
    ref = "refs/remotes/origin/master"
    never, *values = (git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", f"value {n}")
                      for n in range(31))
    started, popen = [], subprocess.Popen.__init__

    def counted(self, *args, **kwargs):
        started.append(args)
        popen(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", counted)

    def asked(commit: str) -> tuple[bool, int]:
        started.clear()
        return landing.once_held(repo, commit), len(started)

    short = asked(never)
    for value in values:
        git(repo, "update-ref", "-m", "moved", ref, value)
    assert short[1] > 0 and asked(never) == short == (False, short[1])
    assert asked(values[9])[0], "held by one old entry only"
    assert not asked("f" * 40)[0], "a commit this clone does not have"
    tip = below = git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "below")
    with monkeypatch.context() as dated:
        dated.setenv("GIT_COMMITTER_DATE", "1980-01-01T00:00:00 +0000")
        for n in range(8):
            tip = git(repo, "commit-tree", "HEAD^{tree}", "-p", tip, "-m", f"dated {n}")
    git(repo, "update-ref", "-m", "moved", ref, tip)
    assert asked(below)[0], "held under commits with dates long before its own"
    monkeypatch.setattr(landing, "_VALUES_AT_ONCE", 7)
    assert all(asked(value)[0] for value in values[::9]), "in whichever group of values"
    newest = git(repo, "commit-tree", "HEAD^{tree}", "-p", values[-1], "-m", "newest")
    git(repo, "update-ref", "-m", "moved", ref, newest)
    lost = repo / ".git" / "objects" / values[-1][:2] / values[-1][2:]
    lost.chmod(0o666)
    lost.unlink()
    assert asked(below)[0], "held in the group of a value whose history is lost"
    assert not asked(never)[0], "held by none, with a value lost"
    (repo / ".git" / "logs" / ref).unlink()
    assert not asked(values[9])[0], "no log"


def test_a_default_branch_renamed_on_origin_is_followed(repo, origin):
    """Red 2026-12-30: against cf63c76, and with the `symbolic-ref` call left out of
    `_fetch_default`, the fix started from the audited commit.
    """
    audit(repo)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    git(origin.bare, "branch", "-m", "master", "main")
    git(origin.clone, "branch", "-m", "main")
    origin.default = "main"
    moved = origin.commit("third.py", "z = 1\n")
    assert start_fix(repo).start_commit == moved


def test_a_fetch_that_never_answers_ends_as_a_failed_one(repo, origin, monkeypatch, capsys):
    """The helper that hangs may outlive git, and must not keep the caller waiting either.

    Red 2026-12-30: against cf63c76, and with no timeout in `_ask_origin`, it took over 20 seconds.
    """
    audited = audit(repo)
    git(repo, "config", "remote.origin.uploadpack", "sleep 20;:")
    monkeypatch.setattr(landing, "FETCH_LIMIT_S", 1, raising=False)
    began = time.monotonic()
    assert start_fix(repo).start_commit == audited
    assert time.monotonic() - began < 15
    said = capsys.readouterr().err
    assert "origin could not be fetched, so its last known state was used" in said
    assert "it did not answer within 1 s" in said


@pytest.mark.parametrize("fetched, limit", [(True, 60), (False, 30)])
def test_gh_gets_less_time_only_after_a_failed_fetch(repo, origin, monkeypatch, fetched, limit):
    """A start waits for the fetch and then for `gh`. After a fetch that failed, perhaps only at its
    limit, `gh` gets less time, because the clients cut a command off after two minutes. A `gh` that
    is ended stores a landing that never publishes, so after a good fetch it keeps its full time.

    Red 2026-12-30: against 404ba68 the limit after a failed fetch was 60, not 30; with the shorter
    one passed after every fetch, the limit after a good one was 30, not 60.
    """
    audit(repo)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    if not fetched:
        origin.bare.rename(origin.bare.with_name("gone.git"))
    asked = []

    def run(argv, **kwargs):
        asked.append((argv[1:4], kwargs["timeout"]))
        return subprocess.CompletedProcess(argv, 0, '{"viewerPermission": "WRITE"}', "")

    monkeypatch.setattr(landing, "_may_push", MAY_PUSH)
    monkeypatch.setattr(bugs_github, "resolve_tool", lambda name, cwd: name)
    monkeypatch.setattr(bugs_github, "subprocess", types.SimpleNamespace(
        run=run, TimeoutExpired=subprocess.TimeoutExpired))
    start_fix(repo)
    assert asked == [(["repo", "view", "owner/name"], limit)]
    assert fix_queue.required(repo, "audit")["local_only"] is False


def test_a_fetch_does_not_ask_for_a_password(repo, tmp_path_factory, monkeypatch):
    """Git does not ask on the terminal, and a credential helper is told not to ask either.

    Red 2026-12-30: against e605176, and with only GCM_INTERACTIVE set in `_ask_origin`, the note
    held "No such device or address"; with only GIT_TERMINAL_PROMPT set, the helper saw ''.
    """
    class Refuses(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="x"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    for name in ("GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "GIT_ASKPASS", "SSH_ASKPASS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(landing, "FETCH_LIMIT_S", 10)
    told = tmp_path_factory.mktemp("helper") / "told"
    for key in ("core.askPass", "http.proxy", "credential.helper"):
        git(repo, "config", key, "")
    git(repo, "config", "--add", "credential.helper",
        f'!f() {{ printf %s "$GCM_INTERACTIVE" > "{told.as_posix()}"; }}; f')
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuses) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            git(repo, "remote", "add", "origin", f"http://127.0.0.1:{server.server_port}/name.git")
            note = landing.fetch(repo).note
        finally:
            server.shutdown()
    assert "terminal prompts disabled" in note
    assert told.read_text(encoding="utf-8") == "never"


def test_a_fetch_that_was_ended_changes_nothing_afterwards(
        repo, origin, tmp_path_factory, monkeypatch):
    """On Windows `git` may be a wrapper, and ending that one alone leaves the fetch running.
    Elsewhere the test puts one in front of it.

    Red 2026-12-30, on Linux: with `proc.send_signal` in place of both `os.killpg` calls in
    `_end_tree`, origin/master had moved to the new commit; with no timeout in `_ask_origin`, DID NOT
    RAISE.
    """
    known = git(repo, "rev-parse", "refs/remotes/origin/master")
    origin.commit("third.py", "z = 1\n")
    git(repo, "config", "remote.origin.uploadpack", "sleep 4;git-upload-pack")
    if sys.platform != "win32":
        real, wrapper = landing.trusted_git(repo), tmp_path_factory.mktemp("wrapper") / "git"
        wrapper.write_text(f'#!/bin/sh\n"{real}" "$@"\nexit $?\n', encoding="utf-8")
        wrapper.chmod(0o755)
        monkeypatch.setattr(landing, "trusted_git", lambda clone: str(wrapper))
    with pytest.raises(landing.LandingError, match="it did not answer within"):
        landing._fetch_branch(repo, "master", time.monotonic() + 1)
    time.sleep(5)
    assert git(repo, "rev-parse", "refs/remotes/origin/master") == known


def test_the_printed_queue_commands_name_their_queue(repo, origin):
    """Red 2026-12-30: against cf63c76 the first message did not match; with `--run` removed from the
    second alone, that one did not.
    """
    audit(repo)
    with pytest.raises(ps.RecordRefused, match="queue stop --run audit --reason"):
        run_start.start("STANDARD", root=repo)
    fix_queue.update(repo, "audit", paused={"at": "2026-12-30T10:00:00Z", "reason": "later"})
    with pytest.raises(ps.RecordRefused, match="queue resume --run audit`"):
        start_fix(repo)
