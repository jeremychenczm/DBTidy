"""The ledger keeps one line per model call and knows what each run paid, also after reopening;
replies from the response cache cost nothing."""

import json

from dbtidy.ledger import Ledger


def row(run, cost, hit=False):
    return {"run": run, "model": "gpt-6-luna", "cost": cost, "hit": hit}


def test_each_call_is_one_line_appended(tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.add(row("a", 0.5))
    ledger.add(row("a", 0.25))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [row("a", 0.5), row("a", 0.25)]


def test_spend_is_counted_per_run_and_cache_hits_are_free(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add(row("a", 0.5))
    ledger.add(row("b", 0.25))
    ledger.add(row("b", 0.25, hit=True))
    assert (ledger.paid["a"], ledger.paid["b"], ledger.total()) == (0.5, 0.25, 0.75)


def test_reopening_a_ledger_restores_its_spend(tmp_path):
    path = tmp_path / "ledger.jsonl"
    Ledger(path).add(row("a", 0.5))
    ledger = Ledger(path)
    ledger.add(row("a", 0.25))
    assert ledger.paid["a"] == 0.75
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2
