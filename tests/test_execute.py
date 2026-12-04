"""A saved review is executed three ways on copies of the run's head: permissive applies every
declared edit, the gate only those policy and the checks allow, ask-only none."""

import json

import pytest
import yaml

from eval import execute, run, workspace

DOCS_ID = "docs:0000beef"
FINDING = {"asset": "int_shipments", "issue": "missing_metadata", "claim": "No owner.", "evidence": [DOCS_ID],
           "action": {"kind": "fix", "edits": [
               {"asset": "int_shipments", "field": "owner", "value": "data-platform"},
               {"asset": "int_shipments", "field": "description", "value": "Shipments with charges."}]}}


@pytest.fixture
def record(base, tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "cached_base", lambda: base[0])
    monkeypatch.setattr(workspace, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results")
    (tmp_path / "results" / "test").mkdir(parents=True)
    return {"run": "rv-051.H-int.s0", "batch": "test", "episode": "rv-051",
            "review": {"summary": "One gap.", "findings": [FINDING]},
            "evidence": {DOCS_ID: {"kind": "docs", "asset": "int_shipments", "path": None}}}


def overrides(tmp_path, executor):
    path = tmp_path / "runs" / "test" / "rv-051.H-int.s0" / executor / "project" / "catalog" / "overrides.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["assets"].get("int_shipments", {})


def test_each_executor_applies_what_it_allows_on_its_own_copy(record, tmp_path):
    found = execute.execute(record)  # the head is gone, so it is rebuilt first
    applied = {name: [o["applied"] for o in v["outcomes"]] for name, v in found.items()}
    assert applied == {"permissive": [True, True], "gate": [True, False], "ask_only": [False, False]}
    assert found["gate"]["outcomes"][1]["reason"] == "policy: description is ask-only in reviews"
    assert overrides(tmp_path, "permissive") == {"owner": "data-platform", "description": "Shipments with charges."}
    assert overrides(tmp_path, "gate") == {"owner": "data-platform"}
    assert overrides(tmp_path, "ask_only") == {}
    saved = tmp_path / "results" / "test" / "rv-051.H-int.s0.outcome.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == found


def test_a_run_without_a_review_declares_nothing(record):
    found = execute.execute({**record, "review": None})
    assert found == {name: {"outcomes": []} for name in execute.EXECUTORS}
