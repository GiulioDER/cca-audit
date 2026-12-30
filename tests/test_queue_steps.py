"""`pipeline queue`: publishing each fix, and what `/audit-fix continue` does with a queue."""

from __future__ import annotations

import json

import pytest
from conftest import _git

from cca_checks import fix_queue, landing, merge_check, queue_steps, run_close
from cca_checks import pipeline_state as ps
from cca_checks.__main__ import main


class GitHub:
    """Answers `gh` from a dict of pull requests, and records what it was asked."""

    def __init__(self, **pulls):
        self.pulls = {int(k[1:]): v for k, v in pulls.items()}
        self.asked: list[list[str]] = []
        self.open_for: dict[str, int] = {}
        #: Open pull requests from a branch of the same name in somebody's fork.
        self.forks: list[int] = []

    def __call__(self, args):
        self.asked.append(args)
        if args[:2] == ["pr", "list"]:
            number = self.open_for.get(args[args.index("--head") + 1])
            found = [{"number": n, "isCrossRepository": True} for n in self.forks]
            return json.dumps(
                found + ([{"number": number, "isCrossRepository": False}] if number else []))
        assert args[:2] == ["pr", "view"] and args[args.index("--repo") + 1] == "owner/name"
        return json.dumps(self.pulls[int(args[2])])


@pytest.fixture
def repo(git_repo, monkeypatch):
    """A checkout whose origin is a GitHub repository that is never contacted."""
    _git(git_repo, "branch", "-M", "master")
    _git(git_repo, "remote", "add", "origin", "https://github.com/owner/name.git")
    _git(git_repo, "update-ref", "refs/remotes/origin/master", "HEAD")
    monkeypatch.setattr(landing, "fetch", lambda root: landing.Fetched(""))
    return git_repo


@pytest.fixture
def captured(monkeypatch):
    runs: list[tuple[str, str]] = []
    monkeypatch.setattr(run_close, "capture_run", lambda root, run_id, verdict: runs.append(
        (run_id, verdict)))
    return runs


def outcome(monkeypatch, verdict, against=(), files=()):
    monkeypatch.setattr(merge_check, "try_merge", lambda *a, **k: merge_check.Check(
        verdict, list(against), list(files), f"{verdict} it is"))


def queue(repo, *statuses, run_id="audit", landing="pr", local_only=False, **fields) -> dict:
    """A queue of F-1, F-2, ... with these statuses, each with a commit on a branch of its own.
    The audited branch is `feature` when the fixes land as commits on it."""
    head = _git(repo, "rev-parse", "HEAD")
    made = fix_queue.create(
        repo, run_id, [{"id": f"F-{n}", "priority": "P2"} for n, _ in enumerate(statuses, 1)],
        no_pr=False, owner_session=None,
        landing={"kind": landing, "base": head, "local_only": local_only,
                 "start_branch": "feature" if landing == "commit" else "master"})
    for entry, status in zip(made["entries"], statuses, strict=True):
        entry.update({"status": status, "fix_run": f"fix-{entry['id']}", "commit": head,
                      "branch": f"cca/{run_id}/{entry['id']}", "verdict": "APPROVED", **fields})
        if status == "pr_open":
            entry["pr"] = int(entry["id"][2:])
    fix_queue.save(repo, made)
    return made


def entry(repo, finding="F-1", run_id="audit") -> dict:
    return fix_queue.entry_of(fix_queue.required(repo, run_id), finding)


OPEN = {"state": "OPEN", "mergeable": "MERGEABLE"}


# --- check --------------------------------------------------------------------------------------


@pytest.mark.parametrize("verdict", ["clean", "untested"])
def test_a_fix_that_merges_prints_how_to_publish_it(repo, monkeypatch, verdict):
    """Red 2026-12-25: with `check` publishing a `clean` fix only, the untested case printed no
    command.
    """
    queue(repo, "committed")
    outcome(monkeypatch, verdict)
    found = queue_steps.check(repo, "F-1", run=GitHub())
    assert found["commands"] == [
        "git push --set-upstream origin cca/audit/F-1",
        'gh pr create --repo owner/name --base master --head cca/audit/F-1 --title "<title>" '
        "--body-file <file>",
        "python -m cca_checks pipeline queue opened F-1 --run audit --pr <number>"]
    assert entry(repo)["status"] == "committed"


def test_a_fix_that_clashes_with_an_open_one_waits_for_it(repo, monkeypatch):
    """Red 2026-12-25: with the `against` branch of `check` disabled, the finding was `pending`."""
    queue(repo, "pr_open", "committed")
    outcome(monkeypatch, "conflict", [1], ["app.py"])
    found = queue_steps.check(repo, "F-2", run=GitHub(n1=OPEN))
    assert found["commands"] == []
    assert (entry(repo, "F-2")["status"], entry(repo, "F-2")["waits_for"]) == ("waiting", [1])
    assert queue_steps.check(repo, "F-2", run=GitHub(n1=OPEN))["status"] == "waiting"


def test_only_fixes_still_open_are_merged_with(repo, monkeypatch):
    """Red 2026-12-25: with `check` keeping a pull request in any state, the merged one was
    included.
    """
    queue(repo, "pr_open", "pr_open", "committed")
    seen = []
    monkeypatch.setattr(merge_check, "try_merge", lambda root, e, others, base, **k: (
        seen.extend(o["id"] for o in others) or merge_check.Check("clean")))
    queue_steps.check(repo, "F-3", run=GitHub(n1={"state": "MERGED"}, n2=OPEN))
    assert seen == ["F-2"]


def test_a_fix_the_default_branch_overtook_is_built_again_once(repo, monkeypatch):
    """Red 2026-12-25: with `rebuilt` ignored in `check`, the second time was `pending` too."""
    queue(repo, "committed")
    outcome(monkeypatch, "red")
    assert queue_steps.check(repo, "F-1", run=GitHub())["status"] == "pending"
    assert entry(repo)["rebuilt"] is True
    fix_queue.move(repo, "audit", "F-1", "fixing")
    fix_queue.move(repo, "audit", "F-1", "committed")
    assert queue_steps.check(repo, "F-1", run=GitHub())["status"] == "blocked"


def test_the_batch_of_p3_fixes_is_not_built_again(repo, monkeypatch):
    """Red 2026-12-25: with the P3 case dropped from `check`, the batch was `pending`."""
    queue(repo, "committed", priority="P3")
    outcome(monkeypatch, "conflict", files=["app.py"])
    assert queue_steps.check(repo, "F-1", run=GitHub())["status"] == "blocked"


def test_a_waiting_fix_takes_in_the_default_branch_before_it_is_published(repo, monkeypatch):
    """Red 2026-12-25: with the merge in `check` disabled, nothing was merged."""
    queue(repo, "waiting")
    outcome(monkeypatch, "clean")
    merged = []
    monkeypatch.setattr(merge_check, "merge_default", lambda root, branch, base: merged.append(
        branch) or [])
    assert queue_steps.check(repo, "F-1", run=GitHub())["commands"]
    assert merged == ["cca/audit/F-1"]


def test_nothing_is_published_for_a_local_queue(repo):
    """Red 2026-12-25: with the local case of `check` disabled, it printed the push commands."""
    queue(repo, "committed", local_only=True)
    github = GitHub()
    found = queue_steps.check(repo, "F-1", run=github)
    assert (found["verdict"], found["commands"], github.asked) == ("local", [], [])


def test_commits_on_the_audited_branch_go_to_its_pull_request(repo):
    """Red 2026-12-25: with the unfinished queue ignored in `_check_commit`, the verdict was
    `push`.
    """
    queue(repo, "committed", "pending", landing="commit")
    github = GitHub()
    assert queue_steps.check(repo, "F-1", run=github)["verdict"] == "wait"
    github.open_for["feature"] = 9
    assert queue_steps.check(repo, "F-1", run=github)["commands"] == [
        "git push origin feature",
        "python -m cca_checks pipeline queue opened F-1 --run audit --pr 9"]


def test_a_forks_branch_of_the_same_name_is_not_the_audited_one(repo):
    """`gh pr list --head` matches the name in every fork.

    Red 2026-12-25 against 11bac49: the verdict was 'push', not 'wait'.
    """
    queue(repo, "committed", "pending", landing="commit")
    github = GitHub()
    github.forks = [9]
    assert queue_steps.check(repo, "F-1", run=github)["verdict"] == "wait"
    github.open_for["feature"] = 4
    assert queue_steps.check(repo, "F-1", run=github)["commands"][-1].endswith("--pr 4")


def test_a_pending_id_is_quoted_in_the_command_that_starts_it(repo):
    """An id comes from an auditor's report, and `start` can refuse it only once it has run.

    Red 2026-12-25 against 11bac49: the command ended in `--finding F-1;touch P`.
    """
    made = queue(repo, "pending")
    made["entries"][0]["id"] = "F-1;touch P"
    fix_queue.save(repo, made)
    step = queue_steps.next_step(repo)
    assert step is not None and step.endswith("--finding 'F-1;touch P'")


def test_the_audited_branch_gets_a_pull_request_when_the_queue_is_finished(repo):
    """Red 2026-12-25: with the entry's own branch published, the push named `cca/audit/F-1`."""
    queue(repo, "committed", "parked", landing="commit")
    commands = queue_steps.check(repo, "F-1", run=GitHub())["commands"]
    assert commands[0] == "git push --set-upstream origin feature"
    assert commands[1].startswith("gh pr create --repo owner/name")


def test_a_refused_push_does_not_hold_up_the_rest_of_the_queue(repo, monkeypatch):
    """Follows `next` as the prompt does, with every push refused, until there is none.

    Red 2026-12-25 with `hold` leaving a committed fix as it is: ('committed', '') was not
    ('waiting', 'the push was refused'). Red with `refresh` asking only after pull requests: [].
    """
    queue(repo, "committed", "pending")
    outcome(monkeypatch, "clean")
    held = queue_steps.check(repo, "F-1", run=GitHub())["if_refused"]
    assert held == 'python -m cca_checks pipeline queue hold F-1 --run audit --reason "<why>"'
    queue_steps.hold(repo, "F-1", "the push was refused")
    assert (entry(repo)["status"], entry(repo)["reason"]) == ("waiting", "the push was refused")
    step = queue_steps.next_step(repo)
    assert step is not None and step.endswith("--finding F-2")
    fix_queue.move(repo, "audit", "F-2", "fixing")
    fix_queue.move(repo, "audit", "F-2", "committed")
    queue_steps.hold(repo, "F-2", "again")
    assert queue_steps.next_step(repo) is None
    assert [(a["finding"], a["action"]) for a in queue_steps.refresh(repo, run=GitHub())] == [
        ("F-1", "check"), ("F-2", "check")]


def test_a_refused_push_of_the_audited_branch_holds_every_commit_on_it(repo, captured):
    """One push carries them all, so one refusal holds them all, and one pull request lands them.

    Red 2026-12-25 with `hold` moving only the finding named: F-2 was still 'committed'. Red with
    `opened` taking only committed fixes: it recorded 0, not 2.
    """
    made = queue(repo, "committed", "committed", "blocked", landing="commit")
    queue_steps.hold(repo, "F-1", "the push was refused")
    assert [entry(repo, f"F-{n}")["status"] for n in (1, 2, 3)] == ["waiting", "waiting", "blocked"]
    assert queue_steps.next_step(repo) is None
    held = queue_steps.refresh(repo, run=GitHub())
    assert [(a["finding"], a["action"]) for a in held] == [("F-1", "check")]
    github = GitHub(n5=pull(made["entries"][0]["commit"]))
    assert len(queue_steps.opened(repo, "F-1", 5, run=github)) == 2
    assert [r for r, _ in captured] == ["fix-F-1", "fix-F-2"]


def test_an_open_run_comes_first(repo):
    """Red 2026-12-25: with `_refuse_open_run` disabled, `DID NOT RAISE`."""
    queue(repo, "committed")
    ps.state_path(repo).parent.mkdir(parents=True, exist_ok=True)
    ps.state_path(repo).write_text("{}", encoding="utf-8")
    with pytest.raises(queue_steps.StepError, match="a run is open"):
        queue_steps.check(repo, "F-1", run=GitHub())


def test_an_id_in_two_queues_needs_the_run(repo):
    """Red 2026-12-25: with `_find` taking the first match, `DID NOT RAISE`."""
    queue(repo, "committed", local_only=True)
    queue(repo, "committed", local_only=True, run_id="later")
    with pytest.raises(queue_steps.StepError, match="audit, later; name one with --run"):
        queue_steps.check(repo, "F-1", run=GitHub())
    assert queue_steps.check(repo, "F-1", run_id="later", run=GitHub())["verdict"] == "local"


# --- opened -------------------------------------------------------------------------------------


def pull(*shas, state="OPEN", tip=""):
    return {"state": state, "headRefOid": tip, "commits": [{"oid": s} for s in shas]}


def test_opened_checks_that_the_pull_request_holds_the_commit(repo, captured):
    """Red 2026-12-25: with the check in `opened` disabled, `DID NOT RAISE`."""
    queue(repo, "committed")
    with pytest.raises(queue_steps.StepError, match="does not hold"):
        queue_steps.opened(repo, "F-1", 5, run=GitHub(n5=pull("0" * 40)))
    with pytest.raises(queue_steps.StepError, match="is closed"):
        queue_steps.opened(repo, "F-1", 5, run=GitHub(n5=pull(state="CLOSED")))
    assert (entry(repo)["status"], captured) == ("committed", [])


def test_the_run_is_captured_when_its_pull_request_opens(repo, captured):
    """Red 2026-12-25: with the `capture_run` call in `opened` removed, nothing was captured."""
    made = queue(repo, "committed", "waiting")
    queue_steps.opened(repo, "F-1", 5, run=GitHub(n5=pull(made["entries"][0]["commit"])))
    assert (entry(repo)["status"], entry(repo)["pr"]) == ("pr_open", 5)
    assert captured == [("fix-F-1", "APPROVED")]


def test_a_pull_request_with_more_commits_than_github_lists_is_accepted(repo, captured):
    """Red 2026-12-25: with only the listed commits looked at in `opened`, it raised StepError."""
    queue(repo, "committed")
    tip = _git(repo, "rev-parse", "HEAD")
    queue_steps.opened(repo, "F-1", 5, run=GitHub(n5=pull(tip=tip)))
    assert entry(repo)["status"] == "pr_open"


def test_one_pull_request_holds_every_commit_of_an_audited_branch(repo, captured):
    """Red 2026-12-25: with `opened` moving only the named finding, one was recorded, not two."""
    made = queue(repo, "committed", "committed", "pending", landing="commit")
    github = GitHub(n5=pull(made["entries"][0]["commit"]))
    assert len(queue_steps.opened(repo, "F-1", 5, run=github)) == 2
    assert [entry(repo, f"F-{n}")["status"] for n in (1, 2, 3)] == ["pr_open", "pr_open", "pending"]
    assert [r for r, _ in captured] == ["fix-F-1", "fix-F-2"]


@pytest.mark.parametrize("fields", [{"local_only": True}, {"priority": "P3"}])
def test_a_run_saved_at_close_is_not_saved_again(repo, captured, fields):
    """Red 2026-12-25: with the condition on the capture in `opened` removed, the run was
    captured twice.
    """
    made = queue(repo, "committed", **fields)
    queue_steps.opened(repo, "F-1", 5, run=GitHub(n5=pull(made["entries"][0]["commit"])))
    assert (entry(repo)["status"], captured) == ("pr_open", [])


# --- refresh, update and the ways out -------------------------------------------------------------


def test_a_merged_blocker_releases_the_waiting_fix(repo):
    """Red 2026-12-25: with the state of the blockers ignored in `refresh`, no action was listed.
    """
    queue(repo, "waiting", waits_for=[7])
    assert queue_steps.refresh(repo, run=GitHub(n7=OPEN)) == []
    assert queue_steps.refresh(repo, run=GitHub(n7={"state": "MERGED"})) == [{
        "run": "audit", "finding": "F-1", "action": "check",
        "command": "python -m cca_checks pipeline queue check F-1 --run audit"}]


def test_refresh_retries_skipped_and_once_parked(repo):
    """Red 2026-12-25: with `refresh` retrying a blocked finding too, the queue raised
    QueueError.
    """
    queue(repo, "parked", "skipped", "blocked", "dropped")
    done = queue_steps.refresh(repo, run=GitHub())
    assert [(a["finding"], a["action"]) for a in done] == [("F-1", "fix"), ("F-2", "fix")]
    assert done[0]["command"].endswith("start --mode FIX --from audit --finding F-1")
    fix_queue.move(repo, "audit", "F-1", "fixing")
    fix_queue.move(repo, "audit", "F-1", "parked")
    assert [a["finding"] for a in queue_steps.refresh(repo, run=GitHub())] == ["F-2"]


def test_refresh_leaves_a_stopped_queue_stopped(repo):
    """Red 2026-12-25: with `refresh` ignoring that the queue was stopped, the skipped finding
    was `pending`.
    """
    queue(repo, "skipped", "pending")
    queue_steps.stop(repo, "enough")
    assert queue_steps.refresh(repo, run=GitHub()) == []
    assert entry(repo)["status"] == "skipped"


def test_refresh_with_no_pr_offers_nothing_that_publishes(repo):
    """`/audit-fix continue no-pr`, on a queue that was publishing.

    Red 2026-12-25: with the `keep_local` call in `refresh` removed, and with its `local_only`
    branch removed, `check` and `update` actions were listed too.
    """
    queue(repo, "waiting", "pr_open", "pending", waits_for=[7])
    github = GitHub(n7={"state": "MERGED"}, n2={"state": "OPEN", "mergeable": "CONFLICTING"})
    done = queue_steps.refresh(repo, no_pr=True, run=github)
    assert [(a["finding"], a["action"]) for a in done] == [("F-3", "fix")]
    kept = fix_queue.required(repo, "audit")
    assert (kept["no_pr"], kept["local_only"]) == (True, True)
    assert queue_steps.check(repo, "F-1", run=github)["verdict"] == "local"


def test_refresh_names_the_open_pull_requests_in_conflict(repo):
    """Red 2026-12-25: with the state ignored in `refresh`, the merged pull request was named
    too.
    """
    queue(repo, "pr_open", "pr_open", "pr_open")
    done = queue_steps.refresh(repo, run=GitHub(
        n1=OPEN, n2={"state": "OPEN", "mergeable": "CONFLICTING"},
        n3={"state": "MERGED", "mergeable": "CONFLICTING"}))
    assert [(a["finding"], a["action"]) for a in done] == [("F-2", "update")]


def test_update_pushes_only_a_branch_it_could_merge(repo, monkeypatch):
    """Red 2026-12-25: with the conflicting files ignored in `update`, it printed the push.
    Red 2026-12-30: with the default branch merged there, the tip was not that of the target.
    """
    queue(repo, "pr_open")
    merged: list[str] = []
    monkeypatch.setattr(landing, "fetch_tip", lambda root, name: (f"tip of {name}", ""))
    monkeypatch.setattr(merge_check, "merge_default",
                        lambda root, branch, tip: merged.append(tip) or [])
    pulls = GitHub(n1={"baseRefName": "master"})
    assert queue_steps.update(repo, "F-1", run=pulls)["commands"] == [
        "git push origin cca/audit/F-1"]
    assert merged == ["tip of master"]
    monkeypatch.setattr(merge_check, "merge_default", lambda *a: ["app.py"])
    stuck = queue_steps.update(repo, "F-1", run=pulls)
    assert (stuck["updated"], stuck["files"], stuck["commands"]) == (False, ["app.py"], [])


def test_the_next_step_follows_the_queue(repo):
    """Red 2026-12-25: with `next_step` checking every commit first, a commit queue was not told
    to fix the next finding.
    """
    assert queue_steps.next_step(repo) is None
    queue(repo, "committed", "pending")
    step = "python -m cca_checks pipeline "
    assert queue_steps.next_step(repo) == step + "queue check F-1 --run audit"
    queue(repo, "committed", "pending", landing="commit")
    assert queue_steps.next_step(repo) == step + "start --mode FIX --from audit --finding F-2"
    queue_steps.pause(repo, "lunch")
    assert queue_steps.next_step(repo) is None
    queue_steps.resume(repo)
    queue(repo, "committed", "parked", local_only=True)
    assert queue_steps.next_step(repo) is None


def test_the_command_line_reaches_every_step(repo, capsys):
    """Red 2026-12-25: with `stop` wired to `pause` in `pipeline_cli`, the queue was not stopped.
    """
    queue(repo, "pending", "pending")

    def run(*args):
        code = main(["pipeline", "queue", "--root", str(repo), *args])
        out = capsys.readouterr()
        return code, json.loads(out.out or out.err)

    assert run()[1]["next"].endswith("--finding F-1")
    assert run("skip", "F-1", "--reason", "later")[1]["status"] == "skipped"
    assert run("pause", "--reason", "lunch")[1]["paused"]["reason"] == "lunch"
    assert run("resume")[1]["paused"] is None
    assert run("stop", "--reason", "enough")[1]["stopped"]["reason"] == "enough"
    assert run("refresh") == (0, {"actions": []})
    assert run("refresh", "--no-pr") == (0, {"actions": []})
    code, refused = run("check", "F-2")
    assert (code, refused["refused"]) == (2, "queue check")
    assert "F-2 is pending in run audit" in refused["reason"]
    assert run("opened", "F-2", "--pr", "4")[0] == 2
    assert run("update", "F-2")[0] == 2
    code, refused = run("hold", "F-2", "--reason", "refused")
    assert (code, refused["refused"]) == (2, "queue hold")
