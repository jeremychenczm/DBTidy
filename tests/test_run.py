"""The condition runner builds an episode's head, runs the harness through the model client and
saves a record that holds the whole run, with no real path in it. A fake OpenAI client replies."""

import json
from pathlib import Path

import pytest

from eval import run, workspace
from tests.test_llm import Fake

FINAL = json.dumps({"type": "final", "review": {"summary": "Nothing to fix.", "findings": []}})


@pytest.fixture
def folders(base, tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "cached_base", lambda: base[0])
    monkeypatch.setattr(workspace, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(run, "CACHE", tmp_path / "cache")
    return tmp_path


def real_paths(base, tmp_path):
    return {form for p in (workspace.ROOT, Path.home(), base[0], tmp_path) for form in (str(p), p.as_posix(),
                                                                                       json.dumps(str(p))[1:-1])}


def test_a_review_run_is_saved_whole_with_no_real_path(base, folders):
    client = Fake('{"type": "tool", "name": "change_brief", "args": {}}', FINAL)
    record = run.run("H-int", "rv-051", "test", client=client)
    saved = (folders / "results" / "test" / "rv-051.H-int.s0.json").read_text(encoding="utf-8")
    assert json.loads(saved) == record
    assert (record["status"], record["turns"], record["model"], record["effort"]) == ("done", 2, "gpt-6-luna", "low")
    assert [item["kind"] for item in record["evidence"].values()] == ["brief"]
    assert "int_shipments" in record["messages"][3]["content"]  # the brief shows the changed model
    assert [row["hit"] for row in record["calls"]] == [False, False]
    assert len((folders / "results" / "test" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert not {p for p in real_paths(base, folders) if p.lower() in saved.lower()}


def test_an_audit_run_names_its_scope_and_has_no_diff(base, folders):
    client = Fake('{"type": "tool", "name": "read_diff", "args": {}}', FINAL)
    record = run.run("H-raw", "au-001", "test", client=client)
    assert "fct_shipper_billing_v1" in record["messages"][1]["content"]
    assert json.loads(record["messages"][3]["content"])["type"] == "error"  # no read_diff in an audit
    assert record["status"] == "done"
