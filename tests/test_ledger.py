"""The ledger keeps one line per model call and knows what each run paid, also after reopening;
replies from the response cache cost nothing, and a call is refused once a cap is paid."""

import json

import pytest

from dbtidy.ledger import Ledger, SpendCap


def ledger_at(path, batch_cap=10.0, run_cap=1.0):
    return Ledger(path, batch_cap, run_cap)


def row(run, cost, hit=False):
    return {"run": run, "model": "gpt-6-luna", "cost": cost, "hit": hit}


def test_each_call_is_one_line_appended(tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger = ledger_at(path)
    ledger.add(row("a", 0.5))
    ledger.add(row("a", 0.25))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [row("a", 0.5), row("a", 0.25)]


def test_spend_is_counted_per_run_and_cache_hits_are_free(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.jsonl")
    ledger.add(row("a", 0.5))
    ledger.add(row("b", 0.25))
    ledger.add(row("b", 0.25, hit=True))
    assert (ledger.paid["a"], ledger.paid["b"], ledger.total()) == (0.5, 0.25, 0.75)


def test_reopening_a_ledger_restores_its_spend(tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger_at(path).add(row("a", 0.5))
    ledger = ledger_at(path)
    ledger.add(row("a", 0.25))
    assert ledger.paid["a"] == 0.75
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_a_call_is_refused_once_its_run_or_the_batch_has_paid_its_cap(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.jsonl", batch_cap=1.0, run_cap=0.5)
    ledger.add(row("a", 0.4))
    ledger.check("a")  # under both caps, though the next call may pass the run's cap
    ledger.add(row("a", 0.1))
    with pytest.raises(SpendCap, match="run a has paid"):
        ledger.check("a")
    ledger.add(row("b", 0.5))
    with pytest.raises(SpendCap, match="the batch has paid"):
        ledger.check("c")
