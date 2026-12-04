"""The reply protocol: every model reply is exactly one JSON object, a tool call or a final review.

    tool  := {"type": "tool",  "name": <tool name>, "args": {...}}
    final := {"type": "final", "review": {...}}

A single surrounding code fence and surrounding whitespace are tolerated. Anything else is
rejected, saying what was received and what to send instead, and nothing runs. A final
review's content is checked by the harness, which offers one repair.
"""

import json
import re
from dataclasses import dataclass

EXPECTED = ('exactly one JSON object and nothing else: {"type": "tool", "name": <tool name>, "args": {...}} '
            'or {"type": "final", "review": {...}}')
# A model that writes several calls at once tends to read their rejection as broken tools.
ONE_CALL = ("one tool call and nothing after it. Its result comes in the next message: the tools work, "
            "and nothing ran only because the reply held more than one call")
FENCE = re.compile(r"^```[A-Za-z]*[ \t]*\n(.*)\n[ \t]*```$", re.DOTALL)


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict


@dataclass(frozen=True)
class Final:
    review: dict


@dataclass(frozen=True)
class Rejection:
    received: str
    expected: str = EXPECTED

    def message(self):
        return json.dumps({"type": "error", "received": self.received, "expected": self.expected})


def invalid(body, error):
    """The rejection of a reply that is not a single JSON object, in the model's terms."""
    start = body.find("{")
    if start == -1:
        return Rejection("text with no JSON object")
    decoder = json.JSONDecoder()
    try:
        _, end = decoder.raw_decode(body, start)
    except json.JSONDecodeError:
        return Rejection(f"invalid JSON: {error.msg} at line {error.lineno}, column {error.colno}")
    rest = body[end:].strip()
    if "{" in rest:
        try:
            decoder.raw_decode(rest, rest.index("{"))
            return Rejection("more than one JSON object; none of them ran", ONE_CALL)
        except json.JSONDecodeError:
            pass
    return Rejection("text before the JSON object" if not rest else "text around the JSON object")


def parse(text, registry):
    """A ToolCall or Final for a well-formed reply, otherwise a Rejection."""
    body = text.strip()
    fenced = FENCE.match(body)
    if fenced and body.count("```") == 2:
        body = fenced.group(1).strip()
    if not body:
        return Rejection("an empty reply")
    try:
        value = json.loads(body)
    except json.JSONDecodeError as error:
        return invalid(body, error)
    if isinstance(value, list):
        return Rejection(f"a JSON array of {len(value)} items; none of them ran", ONE_CALL)
    if not isinstance(value, dict):
        return Rejection(f"a JSON {type(value).__name__}, not an object")

    kind = value.get("type")
    if kind is None:
        if len(value) == 1 and isinstance(next(iter(value.values())), dict):
            return Rejection(f"the object wrapped in {next(iter(value))!r}; send it without the wrapper")
        return Rejection(f"an object without a \"type\" field (keys: {', '.join(value)})")
    if kind == "result":
        return Rejection("an imitation of a tool result; results come only from the harness")
    if kind not in ("tool", "final"):
        return Rejection(f"an object of type {kind!r}")

    allowed = {"tool": {"type", "name", "args"}, "final": {"type", "review"}}[kind]
    if missing := sorted(allowed - set(value)):
        return Rejection(f"a {kind} object without {', '.join(missing)}")
    if extra := sorted(set(value) - allowed):
        return Rejection(f"a {kind} object with unexpected keys: {', '.join(extra)}")
    if kind == "final":
        if not isinstance(value["review"], dict):
            return Rejection(f"a review of type {type(value['review']).__name__}; the review must be an object")
        return Final(value["review"])

    name, args = value["name"], value["args"]
    if not isinstance(args, dict):
        return Rejection(f"args of type {type(args).__name__}; args must be an object")
    if problems := registry.check(name, args):
        if name not in registry.tools:
            return Rejection(problems[0], f"a tool from the list: {', '.join(sorted(registry.tools))}")
        return Rejection(f"a call to {name!r} that cannot run: {'; '.join(problems)}",
                         f"args matching {json.dumps(registry.tools[name].args, sort_keys=True)}")
    return ToolCall(name, args)
