"""The agent loop: send the conversation to the model, run the tool it calls, and repeat until it
returns a valid review or the run reaches its turn limit.

The model is any callable that takes the message list and returns the reply text, so a scripted
fake stands in for a real client in tests. Messages are {"role": ..., "content": ...} dicts; the
harness answers every reply with one user message holding a JSON result or error.
"""

import json
from dataclasses import dataclass

from dbtidy import protocol, review

MAX_TURNS = 16


@dataclass
class Run:
    messages: list
    status: str = "running"  # then done or turn_limit
    review: dict | None = None
    turns: int = 0

    def end(self, status, review=None):
        self.status, self.review = status, review
        return self


def user(content):
    return {"role": "user", "content": content}


def run(model, system, task, registry, max_turns=MAX_TURNS):
    """Run the loop to its end and return the record: status, review, turns and transcript."""
    result = Run([{"role": "system", "content": system}, user(task)])
    while result.turns < max_turns:
        result.turns += 1
        reply = model(result.messages)
        result.messages.append({"role": "assistant", "content": reply})
        match protocol.parse(reply, registry):
            case protocol.Rejection() as rejection:
                answer = rejection.message()
            case protocol.ToolCall(name, args):
                ok, content = registry.call(name, args)
                answer = json.dumps({"type": "result", "name": name, "ok": ok, "content": content})
            case protocol.Final(found):
                if not (problems := review.errors(found)):
                    return result.end("done", found)
                answer = protocol.Rejection(f"a review that fails validation: {'; '.join(problems)}",
                                            "the final review again, with every problem fixed").message()
        result.messages.append(user(answer))
    return result.end("turn_limit")
