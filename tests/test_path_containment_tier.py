"""What `record L2` says about a path-containment finding on a tier that cannot prove it (DOC-005)."""

from __future__ import annotations

import json
import pathlib

import pytest
from conftest import findings_output, write_output

from cca_checks import pipeline_state as ps
from cca_checks import run_close, run_record, run_start

_PLUGIN = pathlib.Path(__file__).resolve().parents[1] / "cca_checks" / "plugin"
_AUDIT_FIX = _PLUGIN / "commands" / "audit-fix.md"
_CCA_LITE = _PLUGIN / "opencode" / "commands" / "cca-lite.md"


def _record_l2(repo, tier: str, run_id: str) -> None:
    run_start.start(tier, run_id=run_id, root=repo)
    run_record.record("L1", output=write_output(repo), root=repo)
    run_record.record("L2", counts={"unique": 1},
                      output=findings_output(repo, 1, classes={"F-1": "path-containment"}),
                      root=repo)


@pytest.mark.parametrize("tier", ["FAST", "LITE"])
def test_a_light_run_is_told_how_to_go_on(git_repo, tier):
    """Invariant: on FAST and LITE the refusal of a path-containment finding names the run's tier,
    the command that ends the run and the tiers that accept the finding.

    Red 2026-12-30 with layer_outputs.py of commit 6871cf5: on both tiers the reason ended at
    "requires STANDARD or DEEP for path-containment"."""
    with pytest.raises(ps.RecordRefused) as exc:
        _record_l2(git_repo, tier, "r1")
    assert str(exc.value) == (
        f"L2 finding F-1 requires STANDARD or DEEP for path-containment, and this run is {tier}. "
        "Do not change its class or leave it out to pass: end this run with "
        '`python -m cca_checks pipeline abort --reason "<why>"` and tell the user about the '
        "finding, which needs the same code audited at STANDARD or DEEP")


@pytest.mark.parametrize(("path", "start", "end", "said"), [
    (_AUDIT_FIX, "## Defect classes", "\n## ",
     "`record L2` refuses a finding whose `defect_class` is not one of these, an `other` without a "
     "`defect_class_reason`, and, on FAST and LITE, a `path-containment` finding. Never relabel or "
     'drop that one to pass: run `python -m cca_checks pipeline abort --reason "<why>"` with its '
     "id and place in the reason, tell the user, and open the same audit again from Step 0.6 at "
     "STANDARD, or at DEEP when HIGH_STAKES is set; when `fast` was given, ask before you start "
     "the larger audit. The new auditors start afresh: if none raises it, add it to the new L2 "
     "yourself, with the auditor that raised it and an id no other finding there has."),
    (_AUDIT_FIX, "**The L2 file**", "\n\n",
     "and a finding whose `defect_class` is not in § Defect classes, or is `path-containment` on "
     "FAST or LITE (§ Defect classes says how to go on)."),
    (_CCA_LITE, "", None,
     "`record L2` refuses `path-containment` here: never relabel or drop such a finding to pass. "
     'Run `python -m cca_checks pipeline abort --reason "<its id and file:line>"`, report every '
     "finding you have, say that this one needs `/audit-fix deep` with the same arguments "
     "(`/audit-fix hunt <path>`, with `no-fix` if it was given, for code the diff does not "
     "touch), then stop."),
], ids=["defect-classes", "the-l2-file", "cca-lite"])
def test_the_command_files_say_how_to_go_on(path, start, end, said):
    """Invariant: each passage an agent reads before `record L2` says that FAST and LITE refuse a
    path-containment finding and how to go on without relabelling or dropping it.

    Red 2026-12-30 with audit-fix.md of commit 6871cf5 for the first two passages, and with
    cca-lite.md of that commit for the third: the new sentences were not in the passage."""
    text = path.read_text(encoding="utf-8")
    passage = text[text.index(start):]
    if end is not None:
        passage = passage[:passage.index(end)]
    assert said in " ".join(passage.split())


@pytest.mark.parametrize("tier", ["STANDARD", "DEEP"])
def test_the_same_finding_is_recorded_at_a_larger_tier(git_repo, tier):
    """Control, green before and after."""
    with pytest.raises(ps.RecordRefused):
        _record_l2(git_repo, "FAST", "r1")
    run_close.abort("F-1 app.py:1 needs a larger tier", git_repo)
    _record_l2(git_repo, tier, "r2")
    state = ps.load(git_repo)
    assert state is not None and state.run_id == "r2"
    [row] = json.loads((git_repo / state.layers["L2"]["output"]).read_text(encoding="utf-8"))
    assert row["defect_class"] == "path-containment"
