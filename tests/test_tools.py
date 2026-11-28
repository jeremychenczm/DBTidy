"""The tool registry renders specs, rejects bad calls before they run, and contains failures."""

import pytest

from dbtidy.tools import Registry, Tool

ECHO = Tool("echo", "Return the text, repeated.",
            {"type": "object", "additionalProperties": False, "required": ["text"],
             "properties": {"text": {"type": "string"}, "times": {"type": "integer", "minimum": 1}}},
            lambda text, times=1: text * times)
BROKEN = Tool("broken", "Always fails.", {"type": "object", "additionalProperties": False, "properties": {}},
              lambda: 1 / 0)
TOOLS = Registry([ECHO, BROKEN])


def test_spec_lists_every_tool_with_its_schema():
    spec = TOOLS.spec()
    assert "echo: Return the text, repeated." in spec and '"required": ["text"]' in spec and "broken:" in spec


def test_valid_call_runs():
    assert TOOLS.check("echo", {"text": "ab", "times": 2}) == []
    assert TOOLS.call("echo", {"text": "ab", "times": 2}) == (True, "abab")


@pytest.mark.parametrize("name,args,words", [
    ("grep", {}, "unknown tool 'grep'; available: broken, echo"),
    ("echo", {}, "args: 'text' is a required property"),
    ("echo", {"text": 3}, "args.text: 3 is not of type 'string'"),
    ("echo", {"text": "a", "times": 0}, "args.times: 0 is less than the minimum of 1"),
    ("echo", {"text": "a", "loud": True}, "args: Additional properties are not allowed ('loud' was unexpected)"),
])
def test_bad_calls_are_rejected_before_running(name, args, words):
    assert words in TOOLS.check(name, args)


def test_a_failing_tool_reports_instead_of_raising():
    assert TOOLS.call("broken", {}) == (False, "ZeroDivisionError: division by zero")


def test_open_argument_schemas_are_refused():
    loose = Tool("loose", "Takes anything.", {"type": "object"}, lambda **kw: "")
    with pytest.raises(ValueError, match="additionalProperties false"):
        Registry([loose])
