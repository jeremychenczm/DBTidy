"""The agent loop, driven by a scripted model: tool calls get results, a valid review ends the run,
and every other reply gets an error the model can act on."""

import dataclasses
import json
from pathlib import Path

from dbtidy import harness
from dbtidy.ledger import SpendCap
from dbtidy.tools import Registry, Tool

DOCS_TEXT = {"fct_shipper_billing": "Bills delivered and returned shipments."}
DOCS = Tool("docs", "Documentation of a model.",
            {"type": "object", "additionalProperties": False, "required": ["asset"],
             "properties": {"asset": {"type": "string"}}},
            lambda asset: DOCS_TEXT[asset], lambda asset: {"kind": "docs", "asset": asset})
LOG = Tool("log", "The build log.", {"type": "object", "additionalProperties": False, "properties": {}},
           lambda: "line\n" * 2000)
WORKSPACE = Path.cwd() / ".runs" / "run-1"
WHERE = Tool("where", "Where the build wrote.", {"type": "object", "additionalProperties": False, "properties": {}},
             lambda: f"wrote {WORKSPACE / 'project' / 'target'}")
TOOLS = Registry([DOCS, LOG, WHERE])

CALL = '{"type": "tool", "name": "docs", "args": {"asset": "fct_shipper_billing"}}'
REVIEW = {"summary": "No obligations.", "findings": []}
FINAL = json.dumps({"type": "final", "review": REVIEW})
BAD_FINAL = json.dumps({"type": "final", "review": {"summary": "No obligations."}})


class Scripted:
    """A fake model: replays fixed replies in order and keeps every conversation it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def __call__(self, messages):
        self.seen.append(list(messages))
        return self.replies.pop(0)


def go(*replies):
    model = Scripted(*replies)
    return harness.run(model, "SYSTEM", "TASK", TOOLS, WORKSPACE), model


def answers(result):
    """The harness's replies to the model, parsed."""
    return [json.loads(m["content"]) for m in result.messages[2:] if m["role"] == "user"]


def test_a_tool_call_gets_its_result_and_a_valid_review_ends_the_run():
    result, _ = go(CALL, FINAL)
    assert (result.status, result.review, result.turns) == ("done", REVIEW, 2)
    [evidence_id] = result.evidence
    assert answers(result) == [{"type": "result", "name": "docs", "ok": True, "evidence_id": evidence_id,
                                "content": "Bills delivered and returned shipments."}]


def test_an_evidence_result_is_recorded_under_the_id_the_model_sees():
    result, _ = go(CALL, FINAL)
    evidence_id = answers(result)[0]["evidence_id"]
    assert evidence_id.startswith("docs:")
    assert result.evidence == {evidence_id: {"kind": "docs", "asset": "fct_shipper_billing", "path": None}}


def test_a_result_that_is_not_evidence_has_no_id():
    result, _ = go('{"type": "tool", "name": "log", "args": {}}', FINAL)
    assert answers(result)[0]["evidence_id"] is None and result.evidence == {}


def test_the_model_never_sees_the_workspace_path():
    result, _ = go('{"type": "tool", "name": "where", "args": {}}', FINAL)
    content = answers(result)[0]["content"]
    assert content.startswith("wrote /workspace") and str(WORKSPACE) not in content


def test_the_model_sees_the_system_prompt_the_task_and_every_prior_turn():
    result, model = go(CALL, FINAL)
    assert model.seen[0] == [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "TASK"}]
    assert model.seen[1] == result.messages[:4]


def test_a_failing_tool_is_reported_and_the_run_goes_on():
    result, _ = go('{"type": "tool", "name": "docs", "args": {"asset": "fct_missing"}}', FINAL)
    assert answers(result)[0] == {"type": "result", "name": "docs", "ok": False, "evidence_id": None,
                                  "content": "KeyError: 'fct_missing'"}
    assert result.status == "done" and result.evidence == {}


def test_a_malformed_reply_gets_an_error_and_the_run_goes_on():
    result, _ = go("I will read the docs first.", FINAL)
    error = answers(result)[0]
    assert error["type"] == "error" and error["received"] == "text with no JSON object"
    assert (result.status, result.errors) == ("done", 1)


def test_three_rejected_replies_in_a_row_end_the_run():
    result, _ = go("Let me think.", "[]", '{"type": "answer"}')
    assert (result.status, result.review, result.turns, result.errors) == ("protocol_error", None, 3, 3)


def test_rejections_apart_do_not_end_the_run():
    result, _ = go("Let me think.", CALL, "[]", CALL, '{"type": "answer"}', FINAL)
    assert (result.status, result.errors) == ("done", 3)


def test_an_invalid_review_is_sent_back_once_with_its_problems():
    result, _ = go(BAD_FINAL, FINAL)
    error = answers(result)[0]
    assert error["type"] == "error" and "review: 'findings' is a required property" in error["received"]
    assert (result.status, result.review, result.repairs) == ("done", REVIEW, 1)


def test_an_invalid_review_on_the_last_turn_still_gets_its_repair():
    result, _ = go(*[CALL] * (harness.MAX_TURNS - 1), BAD_FINAL, FINAL)
    assert (result.status, result.turns, result.repairs) == ("done", harness.MAX_TURNS + 1, 1)


def test_a_second_invalid_review_ends_the_run():
    result, _ = go(BAD_FINAL, CALL, BAD_FINAL)
    assert (result.status, result.review, result.turns, result.repairs) == ("invalid_review", None, 3, 1)


def test_long_tool_output_is_cut_and_marked():
    result, _ = go('{"type": "tool", "name": "log", "args": {}}', FINAL)
    content = answers(result)[0]["content"]
    assert content == "line\n" * 1600 + "\n[truncated: showing 8000 of 10000 characters]"


def test_a_tool_can_set_its_own_output_limit():
    tools = Registry([dataclasses.replace(LOG, limit=12000)])
    result = harness.run(Scripted('{"type": "tool", "name": "log", "args": {}}', FINAL), "SYSTEM", "TASK", tools,
                         WORKSPACE)
    assert answers(result)[0]["content"] == "line\n" * 2000


def test_context_size_is_recorded_for_every_turn():
    result, model = go(CALL, FINAL)
    assert result.context == [sum(len(m["content"]) for m in seen) for seen in model.seen]
    assert result.context[0] == len("SYSTEM") + len("TASK") and result.context[1] > result.context[0]


def test_the_run_stops_when_the_model_refuses_a_call_at_the_spend_cap():
    def capped(messages):
        if len(messages) > 2:
            raise SpendCap("run run-1 has paid $1.0000 of its $1.0 cap")
        return CALL

    result = harness.run(capped, "SYSTEM", "TASK", TOOLS, WORKSPACE)
    assert (result.status, result.review, len(result.messages)) == ("spend_cap", None, 4)


def test_the_run_stops_at_the_turn_limit():
    result, _ = go(*[CALL] * harness.MAX_TURNS)
    assert (result.status, result.review, result.turns) == ("turn_limit", None, harness.MAX_TURNS)
