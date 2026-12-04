"""The model client sends the conversation to the Responses API, prices each reply at list price
and caches it, so a rerun replays the same replies for free; a different sample is a new call."""

import json
from types import SimpleNamespace

import pytest

from dbtidy import llm
from dbtidy.ledger import Ledger, SpendCap

MESSAGES = [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "TASK"}]
USAGE = {"input": 1000, "cached": 200, "written": 300, "output": 100, "reasoning": 40}


class Fake:
    """Stands in for openai.OpenAI(): returns the given replies in order and keeps the requests."""

    def __init__(self, *texts):
        self.texts, self.requests = list(texts), []
        self.responses = self

    def create(self, **request):
        self.requests.append(request)
        usage = SimpleNamespace(
            input_tokens=USAGE["input"], output_tokens=USAGE["output"],
            input_tokens_details=SimpleNamespace(cached_tokens=USAGE["cached"], cache_write_tokens=USAGE["written"]),
            output_tokens_details=SimpleNamespace(reasoning_tokens=USAGE["reasoning"]))
        return SimpleNamespace(output_text=self.texts.pop(0), status="completed", usage=usage)


def rows(ledger):
    return [json.loads(line) for line in ledger.path.read_text(encoding="utf-8").splitlines()]


def model(tmp_path, client, sample=0, run_cap=1.0):
    ledger = Ledger(tmp_path / "ledger.jsonl", 10.0, run_cap)
    return llm.Model("gpt-6-luna", "low", ledger, tmp_path / "cache", "run-1", "H-int", sample, client), ledger


def test_each_input_token_is_billed_once_at_its_rate():
    # 500 uncached at $0.10, 200 cached at $0.01, 300 written at $0.125, 100 output at $0.50, per million.
    assert llm.cost("gpt-6-luna", USAGE) == pytest.approx((50 + 2 + 37.5 + 50) / 1e6)


def test_a_call_returns_the_reply_and_writes_a_ledger_row(tmp_path):
    client = Fake("REPLY")
    call, ledger = model(tmp_path, client)
    assert call(MESSAGES) == "REPLY"
    assert client.requests == [{"model": "gpt-6-luna", "reasoning": {"effort": "low"}, "input": MESSAGES,
                                "store": False}]
    [row] = rows(ledger)
    assert {k: row[k] for k in ("run", "condition", "model", "sample", "hit", "status")} == {
        "run": "run-1", "condition": "H-int", "model": "gpt-6-luna", "sample": 0, "hit": False, "status": "completed"}
    assert {k: row[k] for k in USAGE} == USAGE
    assert ledger.paid["run-1"] == row["cost"] == llm.cost("gpt-6-luna", USAGE)


def test_a_rerun_replays_the_cached_reply_for_free(tmp_path):
    first, ledger = model(tmp_path, Fake("REPLY"))
    first(MESSAGES)
    client = Fake()
    again, ledger = model(tmp_path, client)
    assert again(MESSAGES) == "REPLY" and client.requests == []
    assert [row["hit"] for row in rows(ledger)] == [False, True]
    assert ledger.total() == llm.cost("gpt-6-luna", USAGE)  # only the first call was paid


def test_another_sample_of_the_same_request_is_a_new_call(tmp_path):
    model(tmp_path, Fake("FIRST"))[0](MESSAGES)
    client = Fake("SECOND")
    assert model(tmp_path, client, sample=1)[0](MESSAGES) == "SECOND" and len(client.requests) == 1


def test_at_the_cap_a_new_call_is_refused_but_cached_replies_still_replay(tmp_path):
    model(tmp_path, Fake("REPLY"), run_cap=0.0001)[0](MESSAGES)  # paid about $0.00014
    client = Fake()
    again, _ = model(tmp_path, client, run_cap=0.0001)
    assert again(MESSAGES) == "REPLY"
    with pytest.raises(SpendCap):
        again(MESSAGES + [{"role": "user", "content": "MORE"}])
    assert client.requests == []
