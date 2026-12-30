"""A fix queue never publishes commits that origin's default branch lacks for want of a check."""

from __future__ import annotations

import json
import os

import pytest
from conftest import _git as git
from test_fix_runs import commit_fix, entry, start_fix
from test_queue_base import (
    Origin,
    audit,
    audited_after_a_rewrite,
    develop,
    fixed,
    github,
    landed,
    old_entry,
    origin,
    own_commit,
    repo,
    stored,
    to_pr,
)

from cca_checks import fix_queue, landing, queue_steps, run_close
from cca_checks import pipeline_state as ps
from cca_checks.__main__ import main

__all__ = ["develop", "origin", "repo"]  # fixtures
UNFETCHED = "origin could not be fetched, so its last known state was used"


@pytest.fixture
def empty(repo, tmp_path_factory):
    """An origin that answers and has no branch, as a repository just created on GitHub."""
    folder = tmp_path_factory.mktemp("remote")
    bare = folder / "github.com" / "owner" / "name.git"
    bare.parent.mkdir(parents=True)
    git(folder, "init", "-q", "--bare", "-b", "main", bare.as_posix())
    git(repo, "branch", "-M", "main")
    git(repo, "remote", "add", "origin", bare.as_posix())
    assert landing.fetch(repo) == ("", True)
    return bare


def committed(repo, start_branch: str | None, **fields) -> None:
    """A queue of an older version whose one fix is committed on a branch of its own."""
    audited = audit(repo)
    git(repo, "switch", "-qc", "cca/audit/F-1")
    (repo / "app.py").write_text("x = 1\nfix = 1\n", encoding="utf-8")
    git(repo, "commit", "-qam", "fix")
    fields = {"base": audited, **fields}
    stored(repo, audited, start_branch, old_entry(
        "F-1", "committed", fix_run="fix-F-1", branch="cca/audit/F-1", commit=git(repo, "rev-parse", "HEAD"), verdict="APPROVED", **fields))


def check(repo) -> dict:
    return queue_steps.check(repo, "F-1", untested="none here", run=github())


@pytest.mark.parametrize("by", ["queue", "deferred"])
@pytest.mark.parametrize("own", [False, True])
def test_no_landing_that_publishes_is_decided_on_an_empty_origin(repo, empty, by, own):
    """`own` is a branch with commits of its own, whose push would carry the whole history too.

    Red 2026-12-30: against dc0bcf7 all four DID NOT RAISE; with the refusal in `_decide` removed, all
    but the queue without `own`, which `_base_of` refuses as well.
    """
    if own:
        git(repo, "switch", "-qc", "feature")
        own_commit(repo)
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known"):
        landed(repo, by)


def test_an_empty_origin_does_not_stop_a_queue_that_publishes_nothing(repo, empty):
    """Red 2026-12-30: with `local_only` ignored by the refusal in `_decide`, the start was
    refused.
    """
    audited = audit(repo, no_pr=True)
    assert start_fix(repo).start_commit == audited
    commit_fix(repo, "F-1")
    assert check(repo)["verdict"] == "local"


@pytest.mark.parametrize("kind", ["pr", "commit"])
def test_a_fix_committed_for_an_empty_origin_is_not_published(repo, empty, kind):
    """Red 2026-12-30: against dc0bcf7, and with the refusal in `queue_steps._check` removed, both
    DID NOT RAISE. With "Then start again" in the refusal of `fix_runs._refuse_unknown_default`,
    both failed on "run the refused command again".
    """
    committed(repo, "main")
    if kind == "commit":
        fix_queue.update(repo, "audit", landing="commit", start_branch="cca/audit/F-1")
    before = fix_queue.path(repo, "audit").read_bytes()
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known") as refused:
        queue_steps.check(repo, "F-1", untested="none here", run=lambda args: "[]")
    assert "run the refused command again" in str(refused.value)
    assert fix_queue.path(repo, "audit").read_bytes() == before


def test_a_fix_for_a_default_branch_the_shell_cannot_name_is_not_published(
        repo, tmp_path_factory):
    """Red 2026-12-30: with one text for every caller in `landing._shell_safe`, "rename it, or work on
    a branch with a plain name, then run the refused command again", it failed on "rename it on
    origin".
    """
    made = Origin(repo, tmp_path_factory.mktemp("remote"), "a$b")
    committed(repo, "a$b")
    with pytest.raises(landing.LandingError, match="cannot be used in a shell command") as refused:
        queue_steps.check(repo, "F-1", untested="none here")
    assert "rename it on origin and run the refused command again" in str(refused.value)
    git(made.bare, "branch", "-m", "a$b", "main")
    assert "--base main " in check(repo)["commands"][1]


def test_a_refused_check_says_that_origin_could_not_be_fetched(repo, empty, capsys):
    """Red 2026-12-30: against 0718c1a, and with `landing.fetch` called directly in
    `queue_steps._check`, stderr was empty.
    """
    committed(repo, "main")
    empty.rename(empty.with_name("gone.git"))
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known"):
        check(repo)
    assert f"note: {UNFETCHED}" in capsys.readouterr().err


def test_an_open_fix_is_not_updated_with_commits_only_this_clone_has(
        repo, origin, monkeypatch, capsys):
    """The clone has nothing of origin's, and cannot fetch it.

    Red 2026-12-30: against 76c55ab, with the default branch as `landing.fetch` left it merged in
    `queue_steps.update`, and with `landing.fetch_tip` taking the local branch, the command ended
    with 0, not 2, and printed the push.
    """
    committed(repo, "master")
    to_pr(repo, "F-1", 1)
    git(repo, "switch", "-q", "master")
    (repo / "unpushed.py").write_text("u = 1\n", encoding="utf-8")
    git(repo, "add", "unpushed.py")
    git(repo, "commit", "-qm", "unpushed")
    git(repo, "switch", "-q", "cca/audit/F-1")
    for ref in git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes").split():
        git(repo, "update-ref", "--no-deref", "-d", ref)
    origin.bare.rename(origin.bare.with_name("gone.git"))
    before = git(repo, "rev-parse", "cca/audit/F-1")
    monkeypatch.setattr(queue_steps, "_pull_request", lambda *args: {"baseRefName": "master"})
    code = main(["pipeline", "queue", "--root", str(repo), "update", "F-1"])
    said = capsys.readouterr()
    assert (code, said.out) == (2, "")
    assert "and this clone does not have it" in said.err
    assert git(repo, "rev-parse", "cca/audit/F-1") == before


def on_master(args) -> str:
    """`gh`, naming master as the branch a pull request targets."""
    return json.dumps({"baseRefName": "master"})


def test_an_open_fix_is_updated_from_the_branch_its_pull_request_targets(repo, origin):
    """Origin's default branch has moved to develop since the pull request was opened.

    Red 2026-12-30: with the default branch merged in `queue_steps.update`, the fix branch lacked
    the new commit of master.
    """
    committed(repo, "master")
    to_pr(repo, "F-1", 1)
    git(origin.clone, "switch", "-qc", "develop")
    origin.default = "develop"
    other = origin.commit("develop_only.py", "d = 1\n")
    git(origin.bare, "symbolic-ref", "HEAD", "refs/heads/develop")
    git(origin.clone, "switch", "-q", "master")
    origin.default = "master"
    wanted = origin.commit("third.py", "z = 1\n")
    git(repo, "fetch", "-q", "origin", "develop")
    found = queue_steps.update(repo, "F-1", run=on_master)
    assert (found["commands"], found["note"]) == (["git push origin cca/audit/F-1"], "")
    assert landing.is_ancestor(repo, wanted, "cca/audit/F-1")
    assert not landing.is_ancestor(repo, other, "cca/audit/F-1")


def test_an_update_that_cannot_fetch_uses_the_last_known_state_and_says_so(repo, origin):
    """The clone has fetched the branch before.

    Red 2026-12-30: with the note left out of `landing.fetch_tip`, the answer's was empty.
    """
    committed(repo, "master")
    to_pr(repo, "F-1", 1)
    known = origin.commit("third.py", "z = 1\n")
    git(repo, "fetch", "-q", "origin")
    origin.bare.rename(origin.bare.with_name("gone.git"))
    found = queue_steps.update(repo, "F-1", run=on_master)
    assert found["commands"] == ["git push origin cca/audit/F-1"]
    assert UNFETCHED in found["note"]
    assert landing.is_ancestor(repo, known, "cca/audit/F-1")


def test_an_update_is_refused_when_gh_does_not_name_the_target(repo, origin):
    """The answer holds no `baseRefName`.

    Red 2026-12-30: with the refusal in `queue_steps.update` disabled, it was refused for another
    reason: origin's branch None could not be fetched.
    """
    committed(repo, "master")
    to_pr(repo, "F-1", 1)
    with pytest.raises(queue_steps.StepError, match="did not name the branch that pull request 1"):
        queue_steps.update(repo, "F-1", run=lambda args: "{}")


@pytest.mark.parametrize("waits", [False, True])
def test_the_check_of_a_commit_landing_notes_that_origin_could_not_be_fetched(repo, origin, waits):
    """`waits`: another finding is still to be fixed, so the answer has a note of its own.

    Red 2026-12-30: against 0718c1a, and with `fetched.note` left out of `notes` in
    `queue_steps._check`, neither answer held the fetch note; with `_check_commit`'s own left out,
    the second lost that; with `note` always set there, the first held one after a clean fetch.
    """
    committed(repo, "master")
    later = [old_entry("F-2", "pending")] if waits else []
    fix_queue.update(repo, "audit", landing="commit", start_branch="cca/audit/F-1",
                     entries=[entry(repo), *later])

    def answer() -> dict:
        return queue_steps.check(repo, "F-1", untested="none here", run=lambda args: "[]")

    fetched = answer()
    assert (fetched["verdict"], "note" in fetched) == ("wait" if waits else "push", waits)
    origin.bare.rename(origin.bare.with_name("gone.git"))
    found = answer()
    own, said, _ = found.pop("note", "").partition(UNFETCHED)
    assert (own, said) == (f"{fetched.pop('note')}; " if waits else "", UNFETCHED)
    assert found == fetched


@pytest.mark.parametrize("pull", [False, True])
def test_fixes_that_are_commits_on_the_default_branch_are_not_pushed_to_it(
        repo, develop, monkeypatch, pull):
    """A clone that took another branch for the default stored such a landing. `pull`: an open pull
    request comes from the default branch. Both ways out that the refusal names work.

    Red 2026-12-30: against c262f79 both DID NOT RAISE. With the landing ignored in that refusal,
    `test_a_committed_fix_that_may_be_published_still_is[True]` was refused; with the branch ignored,
    `test_the_check_of_a_commit_landing_notes_that_origin_could_not_be_fetched` was, in both cases.
    With the clause about every commit left out of the message, the assertion on it failed in both.
    """
    committed(repo, "develop")
    git(repo, "branch", "-M", "cca/audit/F-1", "develop")
    fix_queue.update(repo, "audit", landing="commit",
                     entries=[{**entry(repo), "branch": "develop"}])
    before = fix_queue.path(repo, "audit").read_bytes()
    pulls = [{"number": 9, "isCrossRepository": False}] if pull else []
    with pytest.raises(ps.RecordRefused,
                       match="develop is origin's default branch and the fixes") as refused:
        queue_steps.check(repo, "F-1", untested="none here", run=lambda args: json.dumps(pulls))
    assert "which carries every commit on it that origin lacks" in str(refused.value)
    assert fix_queue.path(repo, "audit").read_bytes() == before

    git(repo, "push", "-q", "origin", "develop:refs/heads/fixes")
    seen = {"state": "OPEN", "headRefOid": git(develop.bare, "rev-parse", "fixes")}
    monkeypatch.setattr(run_close, "capture_run", lambda root, run_id, verdict: None)
    queue_steps.opened(repo, "F-1", 5, run=lambda args: json.dumps(seen))
    assert (entry(repo)["status"], entry(repo)["pr"]) == ("pr_open", 5)
    fix_queue.path(repo, "audit").write_bytes(before)
    queue_steps.refresh(repo, no_pr=True, run=github())
    assert check(repo)["verdict"] == "local"


def on_a_second_branch(repo, origin) -> None:
    """The clone knows master as origin's default branch. The user has a commit of their own on
    `develop`, which origin has as well."""
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    git(repo, "push", "-q", "origin", "master:refs/heads/develop")
    git(repo, "switch", "-qc", "develop")
    own_commit(repo)


@pytest.mark.parametrize("fetched, here", [(True, True), (False, True), (False, False)])
def test_fixes_on_a_branch_that_became_the_default_one_are_not_pushed_to_it(
        repo, origin, monkeypatch, capsys, fetched, here):
    """Origin keeps the old default branch. Not `fetched`: origin says which branch is its default
    one, and the fetch of that one fails. Not `here`: this clone does not have it either, until the
    plain fetch that follows. A queue that publishes nothing carries on in each case.

    Red 2026-12-30: against bcddb83 all three DID NOT RAISE; with the known branch fetched first in
    `_fetch_default`, the fetched one did not; with `origin/HEAD` set only after a fetch that worked,
    the second did not, and with `raise failed` left out its note was missing; with the failure
    raised there for a branch that is not `here`, the third did not.
    """
    on_a_second_branch(repo, origin)
    audit(repo)
    fixed(repo)
    queue = fix_queue.required(repo, "audit")
    assert (queue["landing"], queue["start_branch"]) == ("commit", "develop")
    fix_queue.move(repo, "audit", "F-2", "skipped", reason="later")
    git(origin.bare, "symbolic-ref", "HEAD", "refs/heads/develop")

    def fails(*args) -> None:
        raise landing.LandingError("no answer")

    if not fetched:
        monkeypatch.setattr(landing, "_fetch_branch", fails)
    if not here:
        git(repo, "update-ref", "-d", "refs/remotes/origin/develop")
    why = "develop is origin's default branch and the fixes" if here \
        else "origin's default branch is not known"
    capsys.readouterr()
    with pytest.raises(ps.RecordRefused, match=why):
        queue_steps.check(repo, "F-1", untested="none here", run=lambda args: "[]")
    assert (UNFETCHED in capsys.readouterr().err) is (here and not fetched)
    queue_steps.refresh(repo, no_pr=True, run=github())
    assert check(repo)["verdict"] == "local"


@pytest.mark.parametrize("by", ["queue", "deferred"])
def test_unpushed_commits_on_a_branch_that_became_the_default_one_are_refused(repo, origin, by):
    """Origin keeps the old default branch.

    Red 2026-12-30: against bcddb83, and with the known branch fetched first in `_fetch_default`,
    both DID NOT RAISE.
    """
    on_a_second_branch(repo, origin)
    git(origin.bare, "symbolic-ref", "HEAD", "refs/heads/develop")
    with pytest.raises(ps.RecordRefused, match="develop is the default branch and holds commits"):
        landed(repo, by)


def test_the_branch_the_clone_knows_is_fetched_when_origin_names_none(repo, origin):
    """Origin's HEAD names a branch that is not there.

    Red 2026-12-30: with the known branch not fetched in `_fetch_default`, the start was refused,
    because origin's default branch was not known.
    """
    audit(repo)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    moved = origin.commit("third.py", "z = 1\n")
    git(origin.bare, "symbolic-ref", "HEAD", "refs/heads/gone")
    assert start_fix(repo).start_commit == moved


def test_an_origin_head_that_is_right_already_is_not_written_again(repo, origin):
    """The worktrees of a clone share it.

    Red 2026-12-30: with the comparison with `_known_name` left out of `_fetch_default`, the file
    had a new time.
    """
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    ref = repo / ".git" / "refs" / "remotes" / "origin" / "HEAD"
    os.utime(ref, (0, 0))
    assert landing.fetch(repo) == ("", False)
    assert ref.stat().st_mtime == 0


def test_a_stored_landing_starts_no_fix_for_an_empty_origin(repo, empty):
    """Red 2026-12-30: against dc0bcf7, and with `_refuse_unknown_default` not called in `_base_of`,
    DID NOT RAISE.
    """
    stored(repo, audit(repo), "main", old_entry("F-1", "pending"))
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known"):
        start_fix(repo)


def recreated(origin) -> None:
    """The repository at origin's address is a new one without commits. The clone keeps what it
    fetched from the old one."""
    git(origin.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    origin.bare.rename(origin.bare.with_name("old.git"))
    git(origin.bare.parent, "init", "-q", "--bare", "-b", "master", origin.bare.as_posix())


@pytest.mark.parametrize("narrow", [False, True])
def test_a_committed_fix_is_not_published_to_an_origin_that_is_empty_now(repo, origin, narrow):
    """`narrow` is a clone made to fetch one branch only, whose fetch fails after origin answered.

    Red 2026-12-30: against e621b31 both DID NOT RAISE; with False in place of `no_default` where
    `landing.fetch` returns a failure, the narrow one did not.
    """
    if narrow:
        git(repo, "config", "remote.origin.fetch", "+refs/heads/master:refs/remotes/origin/master")
    audit(repo)
    fixed(repo)
    recreated(origin)
    before = fix_queue.path(repo, "audit").read_bytes()
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known"):
        check(repo)
    assert fix_queue.path(repo, "audit").read_bytes() == before


@pytest.mark.parametrize("by", ["queue", "deferred", "stored"])
def test_no_fix_that_would_be_published_starts_for_an_origin_that_is_empty_now(repo, origin, by):
    """Red 2026-12-30: against e621b31 all three DID NOT RAISE; with the refusal in `_decide` removed
    the deferred one did not, and with the first one in `_base_of` removed the stored one.
    """
    recreated(origin)
    if by == "stored":
        stored(repo, audit(repo), "master", old_entry("F-1", "pending"))
    with pytest.raises(ps.RecordRefused, match="origin's default branch is not known"):
        start_fix(repo) if by == "stored" else landed(repo, by)


def test_an_origin_that_is_empty_now_does_not_stop_a_queue_that_publishes_nothing(repo, origin):
    """It works on the last known state, which the clone keeps.

    Red 2026-12-30: with `local_only` ignored by the refusal in `_decide`, the start was refused;
    with `--prune` in the plain fetch of `landing.fetch`, it was from the audited commit.
    """
    audit(repo, no_pr=True)
    known = origin.commit("third.py", "z = 1\n")
    git(repo, "fetch", "-q", "origin")
    recreated(origin)
    assert start_fix(repo).start_commit == known
    commit_fix(repo, "F-1")
    assert check(repo)["verdict"] == "local"
    assert git(repo, "rev-parse", "refs/remotes/origin/master") == known


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("start_branch", ["develop", None])
def test_a_fix_committed_before_the_upgrade_does_not_publish_what_origin_lacks(
        repo, develop, start_branch, batch):
    """`batch` is the P3 commit of a deferred run, whose entry holds no base of its own.

    Red 2026-12-30: with the refusal in `queue_steps._check` removed, all four DID NOT RAISE.
    """
    own_commit(repo)
    committed(repo, start_branch, **({"base": None, "priority": "P3"} if batch else {}))
    before = fix_queue.path(repo, "audit").read_bytes()
    with pytest.raises(ps.RecordRefused, match="every pull request would carry them") as refused:
        check(repo)
    assert "queue stop --run audit --reason" in str(refused.value)
    assert fix_queue.path(repo, "audit").read_bytes() == before
    queue_steps.refresh(repo, no_pr=True, run=github())
    assert check(repo)["verdict"] == "local"


@pytest.mark.parametrize("held", [False, True])
def test_a_committed_fix_that_may_be_published_still_is(repo, develop, held):
    """`held`: the default branch holds what the fix started from. Otherwise it started on a
    feature branch, whose queue carries on with a note.

    Red 2026-12-30: with `is_ancestor` ignored in `refuse_unpublishable` the first was refused, and
    with `start_branch` ignored there the second.
    """
    if not held:
        git(repo, "switch", "-qc", "feature")
        own_commit(repo)
    committed(repo, "develop" if held else "feature")
    found = check(repo)
    assert found["commands"][0] == "git push --set-upstream origin cca/audit/F-1"
    assert entry(repo)["status"] == "committed"


def test_a_fix_on_a_commit_the_default_branch_lost_before_the_audit_is_pushed(repo, origin):
    """The start allows it, so a refusal here would send the user round from audit to audit.

    Red 2026-12-30: with `_refuse_rewritten` called for every landing in `refuse_unpublishable`, the
    check was refused.
    """
    audited_after_a_rewrite(repo, origin)
    fixed(repo)
    pulls = json.dumps([{"number": 9, "isCrossRepository": False}])
    found = queue_steps.check(repo, "F-1", untested="none here", run=lambda args: pulls)
    assert found["commands"][0] == "git push origin same"


@pytest.mark.parametrize("branch, kind", [
    ("master", "pr"), ("feature", "pr"), ("master", "commit")])
def test_a_committed_fix_whose_base_was_rewritten_away_is_refused_for_that(
        repo, origin, branch, kind):
    """`branch` was checked out at the audit, at a commit the default branch held. A clone that took
    another branch for the default stored the landing `commit` on master.

    Red 2026-12-30: against f15c263, and with the landing `pr` left out of the condition for
    `_refuse_rewritten` in `refuse_unpublishable`, the feature case DID NOT RAISE. Against f15c263,
    with the default branch left out of that condition, and with the call after the next refusal,
    the last case was told to push under another name. With no call, the first was told that master
    held commits origin's lacks; with no refusal in `queue_steps._check`, it DID NOT RAISE.
    """
    if branch != "master":
        git(repo, "switch", "-qc", branch)
    audit(repo)
    fixed(repo)
    queue = fix_queue.required(repo, "audit")
    assert (queue["landing"], queue["start_branch"]) == ("pr", branch)
    fix_queue.update(repo, "audit", landing=kind)
    git(origin.clone, "reset", "-q", "--hard", "HEAD~1")
    origin.commit("third.py", "z = 1\n")
    with pytest.raises(ps.RecordRefused, match="its history was rewritten"):
        check(repo)
