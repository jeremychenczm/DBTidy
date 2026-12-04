"""The agent loop: send the conversation to the model, run the tool it calls, and repeat until it
returns a valid review or the run reaches a limit: the turn limit, three rejected replies in a
row, a second invalid review after its one repair, or the spend cap, when the model refuses to
make a paid call.

The model is any callable that takes the message list and returns the reply text, so a scripted
fake stands in for a real client in tests. Messages are {"role": ..., "content": ...} dicts; the
harness answers every reply with one user message holding a JSON result or error.

Every tool output passes through the run's evidence log: its absolute paths are redacted, and a
successful result of an evidence tool is recorded, with its evidence ID sent to the model.
"""

import json
from dataclasses import dataclass, field

from dbtidy import evidence, ledger, protocol, review

MAX_TURNS = 16
MAX_ERRORS = 3  # rejected replies in a row that end a run
MAX_OUTPUT = 8000  # characters of one tool output the model sees


@dataclass
class Run:
    messages: list
    status: str = "running"  # then done, turn_limit, protocol_error, invalid_review or spend_cap
    review: dict | None = None
    turns: int = 0
    errors: int = 0  # replies the protocol rejected
    repairs: int = 0  # invalid reviews sent back to be fixed; only one is allowed
    context: list = field(default_factory=list)  # characters sent to the model, per turn
    evidence: dict = field(default_factory=dict)  # citation -> {"kind", "asset", "path"}, from the log

    def end(self, status, review=None):
        self.status, self.review = status, review
        return self


def user(content):
    return {"role": "user", "content": content}


def cap(text, limit=MAX_OUTPUT):
    """The text, or its first limit characters and a note saying how much was cut."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n[truncated: showing {limit} of {len(text)} characters]"


def run(model, system, task, registry, workspace, max_turns=MAX_TURNS):
    """Run the loop to its end and return the record: status, review, counts, transcript and the
    evidence observed. workspace is the run's directory, whose absolute path the model never sees."""
    log = evidence.Log(workspace)
    result = Run([{"role": "system", "content": system}, user(task)], evidence=log.items)
    streak, limit = 0, max_turns
    while result.turns < limit:
        result.turns += 1
        result.context.append(sum(len(m["content"]) for m in result.messages))
        try:
            reply = model(result.messages)
        except ledger.SpendCap:
            return result.end("spend_cap")
        result.messages.append({"role": "assistant", "content": reply})
        parsed = protocol.parse(reply, registry)
        streak = streak + 1 if isinstance(parsed, protocol.Rejection) else 0
        match parsed:
            case protocol.Rejection() as rejection:
                result.errors += 1
                if streak == MAX_ERRORS:
                    return result.end("protocol_error")
                answer = rejection.message()
            case protocol.ToolCall(name, args):
                ok, content = registry.call(name, args)
                content = log.redact(content)
                tool = registry.tools[name]
                evidence_id = log.add(content=content, **tool.evidence(**args)) if ok and tool.evidence else None
                answer = json.dumps({"type": "result", "name": name, "ok": ok, "evidence_id": evidence_id,
                                     "content": cap(content, tool.limit or MAX_OUTPUT)})
            case protocol.Final(found):
                if not (problems := review.errors(found)):
                    return result.end("done", found)
                if result.repairs:
                    return result.end("invalid_review")
                result.repairs += 1
                limit = max(limit, result.turns + 1)  # the repair gets a reply even on the last turn
                answer = protocol.Rejection(f"a review that fails validation: {'; '.join(problems)}",
                                            "the final review again, with every problem fixed").message()
        result.messages.append(user(answer))
    return result.end("turn_limit")
