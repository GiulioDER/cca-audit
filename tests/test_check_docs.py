"""`scripts/check_docs.py` counts what makes a document lie, and only in live documents.

Red proof, 2026-11-28, each by a mutation of `scripts/check_docs.py`, restored after:
- `_exists` made to return True: `test_counts_each_defect_in_a_live_document` failed on
  `broken_links == ["missing.md"]` (it was `[]`).
- `kind` made to return "live" for everything:
  `test_evidence_is_not_checked_and_records_need_the_banner` failed on the evidence
  file appearing in `report["live"]`.
- `failures` made to skip its dash comparison:
  `test_the_ratchet_fails_a_rise_and_a_fall_in_dashes` failed on its second assertion,
  `[] == ['a.md: 3 dashes, baseline 2']`.
- A dash added to `docs/feature-map.md`: `test_this_tree_passes_the_doc_check` failed
  listing `docs/feature-map.md: 1 dashes, baseline 0`.
"""

import importlib.util
import json
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _check_docs():
    """Import `scripts/check_docs.py` by path; `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location("_check_docs", _ROOT / "scripts" / "check_docs.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


def test_counts_each_defect_in_a_live_document(tmp_path):
    root = _repo(tmp_path, {
        "README.md": (
            "See [a](docs/a.md) and [gone](missing.md).\n"
            "Code in `cca_checks/real.py` and `cca_checks/gone.py`, output in "
            "`.claude/audits/out/L1.json`.\n"
            "One — dash and one -- more.\n"
            "```\nfenced — dashes do not count\n```\n"
        ),
        "docs/a.md": "Back to [readme](../README.md).\n",
        "cca_checks/real.py": "",
    })
    live = _check_docs().check(root)["live"]
    assert live["README.md"]["broken_links"] == ["missing.md"]
    assert live["README.md"]["missing_paths"] == ["cca_checks/gone.py"]
    assert live["README.md"]["dashes"] == 2
    assert live["docs/a.md"] == {"broken_links": [], "missing_paths": [], "dashes": 0}


def test_evidence_is_not_checked_and_records_need_the_banner(tmp_path):
    root = _repo(tmp_path, {
        "docs/preregistrations/p.md": "[gone](nowhere.md) —\n",
        "docs/superpowers/plans/old.md": "# Plan\n",
        "docs/specs/kept.md": "# Spec\n\n> This is a record of 2026-07-24.\n",
    })
    report = _check_docs().check(root)
    assert "docs/preregistrations/p.md" not in report["live"]
    assert report["records_without_banner"] == ["docs/superpowers/plans/old.md"]


def test_the_ratchet_fails_a_rise_and_a_fall_in_dashes():
    module = _check_docs()
    report = {"records_without_banner": [], "live": {
        "a.md": {"broken_links": [], "missing_paths": [], "dashes": 3},
        "b.md": {"broken_links": [], "missing_paths": [], "dashes": 1},
        "new.md": {"broken_links": [], "missing_paths": [], "dashes": 0},
    }}
    assert module.failures(report, {"a.md": 3, "b.md": 1}) == []
    assert module.failures(report, {"a.md": 2, "b.md": 1}) == ["a.md: 3 dashes, baseline 2"]
    assert module.failures(report, {"a.md": 3, "b.md": 2}) == [
        "b.md: 1 dashes, below baseline 2; lower it with --write-baseline"]


def test_this_tree_passes_the_doc_check():
    module = _check_docs()
    baseline = json.loads((_ROOT / module.BASELINE).read_text(encoding="utf-8"))
    assert module.failures(module.check(_ROOT), baseline) == []
