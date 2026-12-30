"""What `python -m cca_checks pipeline queue` does: land each committed fix, and continue a queue.

It prints the `git push` and `gh pr create` commands and never runs them: publishing is the
client's own act, under its own permission rules. `opened` then checks what was published.
"""

from __future__ import annotations

import json
import pathlib
import shlex

from . import fix_queue, fix_runs, landing, merge_check, run_close
from . import pipeline_state as ps
from .bugs.github import Runner, gh
from .bugs.gitread import remote_repo

CLI = "python -m cca_checks pipeline"


class StepError(ValueError):
    """The step asked for does not fit where the finding, or the checkout, is."""


def _refuse_open_run(root) -> None:
    if ps.state_path(root).exists():
        raise StepError(f"a run is open; close it with `{CLI} close` or retire it with "
                        f"`{CLI} abort --reason` first")


def _find(root, finding: str, run_id: str, *statuses: str) -> tuple[dict, dict]:
    """The queue and entry of `finding`. Ids repeat between audits, so two matches are refused."""
    queues = [fix_queue.required(root, run_id)] if run_id else fix_queue.all_queues(root)
    held = [(q, e) for q in queues for e in q["entries"] if e["id"] == finding]
    fit = [(q, e) for q, e in held if e["status"] in statuses]
    if len(fit) == 1:
        return fit[0]
    if fit:
        raise StepError(f"finding {finding} is in the queues of runs "
                        f"{', '.join(q['run_id'] for q, _ in fit)}; name one with --run")
    found = ", ".join(f"{e['status']} in run {q['run_id']}" for q, e in held) or "in no fix queue"
    raise StepError(f"finding {finding} is {found}; this step takes one that is "
                    f"{' or '.join(statuses)}")


def _repo(root) -> str:
    repo = remote_repo(pathlib.Path(root))
    if repo is None:
        raise StepError("origin is not a GitHub repository, so it has no pull requests")
    return repo


def _pull_request(root, number: int, run: Runner, fields: str) -> dict:
    answer = json.loads(run(["pr", "view", str(number), "--repo", _repo(root), "--json", fields]))
    if not isinstance(answer, dict):
        raise StepError(f"gh gave no usable answer about pull request {number}")
    return answer


def _opened_command(finding: str, run_id: str) -> str:
    return f"{CLI} queue opened {finding} --run {run_id} --pr <number>"


def _publish(root, queue: dict, entry: dict) -> list[str]:
    base = landing.default_branch(root)
    return [
        f"git push --set-upstream origin {entry['branch']}",
        f"gh pr create --repo {_repo(root)} --base {base} --head {entry['branch']} "
        "--title \"<title>\" --body-file <file>",
        _opened_command(entry["id"], queue["run_id"]),
    ]


def _check_commit(root, queue: dict, entry: dict, run: Runner) -> dict:
    """A fix that is a commit on the audited branch: pushed when that branch has a pull request,
    which is opened once the queue has nothing left to fix."""
    branch, repo = queue["start_branch"], _repo(root)
    listed = json.loads(run(["pr", "list", "--repo", repo, "--head", branch, "--state", "open",
                             "--json", "number,isCrossRepository"]))
    # `--head` matches the name in every fork as well.
    own = [pull for pull in listed if not pull["isCrossRepository"]]
    if own:
        return {"verdict": "push", "commands": [
            f"git push origin {branch}",
            f"{CLI} queue opened {entry['id']} --run {queue['run_id']} "
            f"--pr {int(own[0]['number'])}"]}
    if fix_queue.next_pending(queue):
        return {"verdict": "wait", "commands": [],
                "note": f"{branch} has no pull request; it is opened when the queue is finished"}
    return {"verdict": "push", "commands": _publish(root, queue, {**entry, "branch": branch})}


def check(root, finding: str, *, run_id: str = "", untested: str = "", run: Runner = gh) -> dict:
    """Whether a committed or waiting fix may be published now, the commands that do it, and the
    one to run instead when a push or `gh` is refused."""
    found = _check(root, finding, run_id, untested, run)
    if found["commands"]:
        queue, _ = _find(root, finding, run_id, "committed", "waiting")
        found["if_refused"] = (f"{CLI} queue hold {finding} --run {queue['run_id']} "
                               "--reason \"<why>\"")
    return found


def _check(root, finding: str, run_id: str, untested: str, run: Runner) -> dict:
    _refuse_open_run(root)
    queue, entry = _find(root, finding, run_id, "committed", "waiting")
    owner = queue["run_id"]
    if queue["local_only"]:
        return {"finding": finding, "verdict": "local", "commands": [],
                "note": f"nothing is pushed for this queue; the fix is {entry['commit']} on "
                        f"{entry['branch']}"}
    fetched = fix_runs.refresh_origin(root)
    # The P3 commit of a deferred run stores no base of its own: it started from the queue's.
    fix_runs.refuse_unpublishable(root, queue, entry["base"] or queue["base"], fetched)
    if queue["landing"] == "commit":
        answer = _check_commit(root, queue, entry, run)
        notes = [note for note in (answer.get("note"), fetched.note) if note]
        return {"finding": finding, **answer, **({"note": "; ".join(notes)} if notes else {})}
    base = landing.default_tip(root) or queue["base"]
    others = [e for e in queue["entries"] if e["status"] == "pr_open"
              and _pull_request(root, e["pr"], run, "state").get("state") == "OPEN"]
    found = merge_check.try_merge(root, entry, others, base, untested=untested)
    said = found.note + (f"; {fetched.note}" if fetched.note else "")
    commands: list[str] = []
    if found.verdict in ("clean", "untested"):
        if entry["status"] == "waiting":
            merge_check.merge_default(root, entry["branch"], base)
        commands = _publish(root, queue, entry)
    elif found.against:
        fix_queue.move(root, owner, finding, "waiting", waits_for=found.against, reason=said)
    elif entry["rebuilt"] or entry["priority"] == "P3":
        fix_queue.move(root, owner, finding, "blocked", reason=said)
    else:
        fix_queue.move(root, owner, finding, "pending", rebuilt=True, reason=said)
    status = fix_queue.entry_of(fix_queue.required(root, owner), finding)["status"]
    return {"finding": finding, "verdict": found.verdict, "status": status,
            "against": found.against, "files": found.files, "note": said, "commands": commands}


def opened(root, finding: str, number: int, *, run_id: str = "", run: Runner = gh) -> list[dict]:
    """Record the pull request a fix is in, once GitHub shows its commit there, and save its run
    for the bug ledger. On an audited branch, one pull request holds every fix committed so far."""
    queue, entry = _find(root, finding, run_id, "committed", "waiting")
    seen = _pull_request(root, number, run, "state,headRefOid,commits")
    if seen.get("state") == "CLOSED":
        raise StepError(f"pull request {number} is closed")
    shas = {c.get("oid") for c in seen.get("commits") or []}
    tip = str(seen.get("headRefOid") or "")

    def holds(e: dict) -> bool:
        return e["commit"] in shas or bool(tip) and landing.is_ancestor(root, e["commit"], tip)

    if not holds(entry):
        raise StepError(f"pull request {number} does not hold {entry['commit']}, the fix of "
                        f"{finding}; push {entry['branch']} first")
    landed = [entry] if queue["landing"] == "pr" else [
        e for e in queue["entries"] if e["status"] in ("committed", "waiting") and holds(e)]
    for e in landed:
        fix_queue.move(root, queue["run_id"], e["id"], "pr_open", pr=number, waits_for=[])
        # A deferred run saved itself at close, and so did every run of a local queue.
        if e["priority"] != "P3" and not queue["local_only"]:
            run_close.capture_run(root, e["fix_run"], e["verdict"])
    return [{"finding": e["id"], "run": queue["run_id"], "pr": number} for e in landed]


def hold(root, finding: str, reason: str, *, run_id: str = "") -> list[dict]:
    """Set aside a fix whose push or pull request was refused, until the queue is continued, so
    that it does not hold up the findings after it. One push carries every fix of an audited
    branch, so they are held together."""
    queue, entry = _find(root, finding, run_id, "committed", "waiting")
    held = [entry] if queue["landing"] == "pr" else [
        e for e in queue["entries"] if e["status"] in ("committed", "waiting")]
    return [fix_queue.move(root, queue["run_id"], e["id"], "waiting", waits_for=[], reason=reason)
            for e in held]


def _action(queue: dict, entry: dict, action: str, command: str, note: str = "") -> dict:
    return {"run": queue["run_id"], "finding": entry["id"], "action": action,
            "command": f"{CLI} {command}", **({"note": note} if note else {})}


def _fix_command(queue: dict, entry: dict) -> str:
    return f"start --mode FIX --from {queue['run_id']} --finding {shlex.quote(entry['id'])}"


def refresh(root, *, no_pr: bool = False, run: Runner = gh) -> list[dict]:
    """What can move now, one action per finding, for `/audit-fix continue`.

    A skipped finding goes back in the queue, and a parked one does once. A waiting fix is checked
    again when it was put on hold, or when a pull request it waits for has merged or closed, and an
    open pull request that a merge left conflicting is updated. Neither is offered for a queue that
    publishes nothing, which `no_pr` makes of every queue that was not stopped.
    """
    _refuse_open_run(root)
    actions = []
    for queue in fix_queue.all_queues(root):
        if no_pr and not queue["stopped"]:
            queue = fix_queue.keep_local(root, queue["run_id"])
        # One push lands every fix held on an audited branch, so one check is offered for them.
        held = [e["id"] for e in queue["entries"] if e["status"] == "waiting"]
        covered = held[1:] if queue["landing"] == "commit" else []
        for entry in queue["entries"]:
            here = (entry["id"], "--run", queue["run_id"])
            again = entry["status"] == "skipped" or (
                entry["status"] == "parked" and not entry["retried"])
            if again and not queue["stopped"]:
                fix_queue.move(root, queue["run_id"], entry["id"], "pending")
            if entry["status"] == "pending" or again:
                if not queue["stopped"]:
                    actions.append(_action(queue, entry, "fix", _fix_command(queue, entry)))
            elif queue["local_only"] or entry["id"] in covered:
                continue
            elif entry["status"] == "waiting":
                states = [_pull_request(root, n, run, "state").get("state")
                          for n in entry["waits_for"]]
                if not states or any(s in ("MERGED", "CLOSED") for s in states):
                    actions.append(_action(queue, entry, "check", " ".join(("queue check", *here))))
            elif entry["status"] == "pr_open" and queue["landing"] == "pr":
                seen = _pull_request(root, entry["pr"], run, "state,mergeable")
                if (seen.get("state"), seen.get("mergeable")) == ("OPEN", "CONFLICTING"):
                    actions.append(_action(queue, entry, "update",
                                           " ".join(("queue update", *here)),
                                           f"pull request {entry['pr']} has a conflict"))
    return actions


def update(root, finding: str, *, run_id: str = "", run: Runner = gh) -> dict:
    """Merge the branch that an open pull request targets, as origin has it, into the pull request's
    branch. Conflicting lines in a changelog are resolved by keeping both sides; any other conflict
    is reported and the branch left alone."""
    _refuse_open_run(root)
    queue, entry = _find(root, finding, run_id, "pr_open")
    if queue["landing"] != "pr":
        raise StepError(f"{entry['branch']} is the audited branch; merging into it is its owner's")
    target = _pull_request(root, entry["pr"], run, "baseRefName").get("baseRefName")
    if not target:
        raise StepError(f"gh did not name the branch that pull request {entry['pr']} targets")
    tip, note = landing.fetch_tip(root, target)
    files = merge_check.merge_default(root, entry["branch"], tip)
    if files:
        return {"finding": finding, "updated": False, "files": files, "commands": [],
                "note": f"pull request {entry['pr']} conflicts in {', '.join(files)}, which needs "
                        f"a human{'; ' + note if note else ''}"}
    return {"finding": finding, "updated": True, "files": [], "note": note,
            "commands": [f"git push origin {entry['branch']}"]}


def skip(root, finding: str, reason: str, *, run_id: str = "") -> dict:
    queue, entry = _find(root, finding, run_id, "pending", "fixing", "waiting")
    if entry["status"] == "fixing":
        _refuse_open_run(root)
    entry = fix_queue.move(root, queue["run_id"], finding, "skipped", reason=reason)
    if not ps.state_path(root).exists():
        ps.forget_if_done(root)
    return entry


def _halted(queue: dict) -> bool:
    return bool(queue["stopped"] or queue["paused"])


def _the_queue(root, run_id: str, *, halted: bool) -> str:
    """The run whose queue `pause`, `stop` or `resume` means when none is named: the newest one
    that is halted or not, as asked, and still has something to do."""
    if run_id:
        return fix_queue.required(root, run_id)["run_id"]
    fit = [q["run_id"] for q in fix_queue.all_queues(root)
           if _halted(q) is halted and (halted or fix_queue.next_pending(q))]
    if not fit:
        raise StepError(f"no fix queue here is {'paused or stopped' if halted else 'unfinished'}")
    return fit[-1]


def pause(root, reason: str, *, run_id: str = "") -> dict:
    return fix_queue.pause(root, _the_queue(root, run_id, halted=False), reason)


def stop(root, reason: str, *, run_id: str = "") -> dict:
    queue = fix_queue.stop(root, _the_queue(root, run_id, halted=False), reason)
    if not ps.state_path(root).exists():
        ps.forget_if_done(root)
    return queue


def resume(root, *, run_id: str = "") -> dict:
    return fix_queue.unpause(root, _the_queue(root, run_id, halted=True))


def next_step(root) -> str | None:
    """The one command to run next, or None when nothing here can move without a merge."""
    if ps.state_path(root).exists():
        return f"{CLI} status"
    for queue in fix_queue.all_queues(root):
        if _halted(queue):
            continue
        entry = fix_queue.next_pending(queue)
        due = next((e for e in queue["entries"] if e["status"] == "committed"), None)
        if due and not queue["local_only"] and (queue["landing"] == "pr" or entry is None):
            return f"{CLI} queue check {due['id']} --run {queue['run_id']}"
        if entry:
            return f"{CLI} {_fix_command(queue, entry)}"
    return None


def report(root) -> dict:
    return {"queues": fix_queue.all_queues(root), "next": next_step(root)}
