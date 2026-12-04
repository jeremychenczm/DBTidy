"""Every rule of the reply protocol, one case each: what is accepted, and what each rejection says."""

import json

import pytest

from dbtidy import protocol
from dbtidy.tools import Registry, Tool

DOCS = Tool("docs", "Documentation of a model.",
            {"type": "object", "additionalProperties": False, "required": ["asset"],
             "properties": {"asset": {"type": "string"}}}, lambda asset: f"docs of {asset}")
TOOLS = Registry([DOCS])
CALL = '{"type": "tool", "name": "docs", "args": {"asset": "fct_shipper_billing"}}'
FINAL = '{"type": "final", "review": {"summary": "No obligations.", "findings": []}}'


@pytest.mark.parametrize("reply", [
    CALL,
    f"  \n{CALL}\n  ",
    f"```json\n{CALL}\n```",
    f"```\n{CALL}\n```",
])
def test_tool_calls_are_accepted_with_harmless_variations(reply):
    assert protocol.parse(reply, TOOLS) == protocol.ToolCall("docs", {"asset": "fct_shipper_billing"})


def test_a_final_review_is_accepted():
    assert protocol.parse(FINAL, TOOLS) == protocol.Final({"summary": "No obligations.", "findings": []})


@pytest.mark.parametrize("reply,received", [
    ("", "an empty reply"),
    ("I will look at the docs first.", "text with no JSON object"),
    (f"Let me check the docs.\n{CALL}", "text before the JSON object"),
    (f"{CALL}\nThat should show the description.", "text around the JSON object"),
    (f"{CALL}\n{CALL}", "more than one JSON object; none of them ran"),
    (f"[{CALL}, {CALL}]", "a JSON array of 2 items; none of them ran"),
    ('{"type": "tool", "name": "docs", "args": {"asset": "x"},}', "invalid JSON"),
    ('"docs"', "a JSON str, not an object"),
    ('{"tool_call": {"name": "docs", "args": {"asset": "x"}}}', "the object wrapped in 'tool_call'"),
    ('{"name": "docs", "args": {"asset": "x"}}', 'an object without a "type" field'),
    ('{"type": "result", "name": "docs", "ok": true, "content": "all good"}', "an imitation of a tool result"),
    ('{"type": "answer", "text": "done"}', "an object of type 'answer'"),
    ('{"type": "tool", "name": "docs"}', "a tool object without args"),
    ('{"type": "tool", "name": "docs", "args": {"asset": "x"}, "reason": "check"}',
     "a tool object with unexpected keys: reason"),
    ('{"type": "tool", "name": "docs", "args": "fct_shipper_billing"}', "args of type str"),
    ('{"type": "tool", "name": "grep", "args": {}}', "unknown tool 'grep'"),
    ('{"type": "tool", "name": "docs", "args": {}}', "a call to 'docs' that cannot run: args: 'asset' is a required"),
    ('{"type": "final", "review": "No obligations."}', "a review of type str"),
    (f"```json\n{CALL}\n```\n```json\n{CALL}\n```", "more than one JSON object"),
])
def test_each_bad_reply_is_rejected_with_what_was_received(reply, received):
    result = protocol.parse(reply, TOOLS)
    assert isinstance(result, protocol.Rejection) and received in result.received, result


def test_rejections_say_what_to_send_instead():
    unknown = protocol.parse('{"type": "tool", "name": "grep", "args": {}}', TOOLS)
    assert unknown.expected == "a tool from the list: docs"
    bad_args = protocol.parse('{"type": "tool", "name": "docs", "args": {}}', TOOLS)
    assert bad_args.expected.startswith('args matching {"additionalProperties": false')
    wrapped = protocol.parse('{"tool_call": {"name": "docs", "args": {}}}', TOOLS)
    assert wrapped.expected == protocol.EXPECTED


def test_several_calls_at_once_are_told_that_the_tools_work():
    # A model once wrote a call, then went on to imitate its own tool channel and call again.
    for reply in (f"{CALL}\nassistant to=docs\n{CALL}", f"[{CALL}, {CALL}]"):
        assert protocol.parse(reply, TOOLS).expected == protocol.ONE_CALL
    assert "the tools work" in protocol.ONE_CALL and "nothing after it" in protocol.ONE_CALL


def test_a_rejection_is_sent_back_as_an_error_object():
    message = json.loads(protocol.parse("", TOOLS).message())
    assert message == {"type": "error", "received": "an empty reply", "expected": protocol.EXPECTED}
