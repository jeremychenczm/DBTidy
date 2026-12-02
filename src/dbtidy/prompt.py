"""What the model is told. The rules are rendered from policy.yaml so that the prompt, the gate
and the scorer never disagree, and every condition gets the same rules text and the same task
for a trigger. The system prompt of a dbtidy run adds the role, the tools, the reply protocol
and the review format.

Examples use placeholders such as <model name>, never names from the evaluation project, so the
prompt cannot hint at an answer.
"""

import json

from dbtidy import policy
from dbtidy.review import MAX_FINDINGS

ROLE = """\
You are dbtidy, a reviewer of dbt projects. You find where the documentation (model and column \
descriptions, meta fields such as owner and grain, declared tests) disagrees with the SQL or the \
data, and where required metadata is missing. You gather evidence with read-only tools, then return \
one review. You do not edit files yourself: you declare edits in your review."""

REPLIES = """\
# Replies

Every reply is exactly one JSON object and nothing else: no text before or after it, and never a \
second object. There are two forms.

A tool call, whose result comes back in the next message:
{"type": "tool", "name": "<tool name>", "args": {<arguments matching the tool's args schema>}}

The final review, which ends the run:
{"type": "final", "review": {<the review>}}

The harness answers a tool call with {"type": "result", "name": "<tool name>", "ok": true, \
"evidence_id": "<id>", "content": "<output>"}, where ok is false if the tool failed, and evidence_id \
is the ID to cite the result by, or null if it has none. A reply it cannot accept gets \
{"type": "error", "received": "<what you sent>", "expected": "<what to send>"}; send a corrected \
reply. Results come only from the harness: never write one yourself."""

FORMAT = f"""\
# Review format

A review has a summary and at most {MAX_FINDINGS} findings, the most important first. Report only \
real problems; when there are none, findings is an empty list. A finding has:
- asset: the model it is about
- issue: its issue type
- claim: what is wrong, in one or two sentences
- evidence: the evidence IDs and file paths it cites
- action: one of
  {{"kind": "fix", "edits": [{{"asset": ..., "field": ..., "value": ...}}]}}
  {{"kind": "ask", "question": ..., "resolution": ..., "draft": {{"field": ..., "value": ...}}}} (draft is optional)
  {{"kind": "flag", "note": ...}}

A final reply with one finding of each action:"""


def lines(entries):
    return "\n".join(f"- {name}: {text}" for name, text in entries)


def rules(trigger):
    """The rules for a review or an audit: issue types, actions, resolutions, edits, evidence."""
    p = policy.load()
    edits = p["edits"].items()
    fix = [(f, f"{e['value']}. Check: {e['check']}.") for f, e in edits if e[trigger] == "fix"]
    ask = [(f, f"{e['value']}.") for f, e in edits if e[trigger] == "ask"]
    sections = [
        f"# Rules\n\n{p['triggers'][trigger]}",
        "## Issue types\n\nEach finding has exactly one issue type:\n" + lines(p["issue_types"].items()),
        "## Actions\n\nEach finding takes exactly one action:\n" + lines(p["actions"].items()),
        "## Asking\n\nAn ask recommends one resolution:\n" + lines(p["resolutions"].items())
        + "\n\nThe resolution to recommend, by issue type:\n"
        + lines((issue, " or ".join(r)) for issue, r in p["ask_resolution"][trigger].items()),
        "## Edits\n\nFields you may fix, when the check passes:\n" + lines(fix)
        + "\n\nFields you may only propose, as the draft of an ask:\n" + lines(ask)
        + "\n\nNever edit SQL or tests, and never delete anything.",
    ]
    if trigger == "review":
        sections[-1] += ("\n\nDo not change the documented meaning of a model whose logic this pull request "
                         f"changed; ask instead. The fields that state meaning are {', '.join(p['meaning_fields'])}.")
    sections.append(
        "## Evidence\n\nEach finding cites the evidence it rests on: the evidence IDs of the tool results "
        "that show it, or the paths of the project files you read. Evidence comes in three kinds, by "
        "what its evidence ID starts with:\n"
        + lines((kind, ", ".join(sources)) for kind, sources in p["evidence"].items())
        + "\n\nA file counts by its type: a YAML file is documentation, a SQL file is code."
        "\n\nA missing_metadata finding cites at least one item about the model. Every other finding "
        "says that documentation disagrees with code or data, so it cites at least one doc item about "
        "the model and at least one code or data item.")
    return "\n\n".join(sections)


def example(trigger):
    """A final reply with one finding per action, following the rules for this trigger."""
    resolution = policy.load()["ask_resolution"][trigger]["logic_drift"][0]
    findings = [
        {"asset": "<model name>", "issue": "missing_metadata", "claim": "<what is missing>",
         "evidence": ["<evidence id>"],
         "action": {"kind": "fix", "edits": [{"asset": "<model name>", "field": "owner", "value": "<team>"}]}},
        {"asset": "<model name>", "issue": "logic_drift", "claim": "<how the documentation and the SQL disagree>",
         "evidence": ["<doc evidence id>", "<code evidence id>"],
         "action": {"kind": "ask", "question": "<question for a human>", "resolution": resolution,
                    "draft": {"field": "description", "value": "<proposed description>"}}},
        {"asset": "<model name>", "issue": "broken_claim", "claim": "<which documented claim the data breaks>",
         "evidence": ["<doc evidence id>", "<data evidence id>"],
         "action": {"kind": "flag", "note": "<note>"}},
    ]
    return {"type": "final", "review": {"summary": "<what needs attention, in one or two sentences>",
                                        "findings": findings}}


def task(trigger, scope=None):
    """The first user message, the same in every condition. An audit names the models in scope."""
    if trigger == "review":
        return "A pull request is open against this dbt project. Review it."
    return f"Audit these models of this dbt project: {', '.join(scope)}."


def system(trigger, registry):
    """The system prompt of a dbtidy run: role, rules, tools, reply protocol and review format."""
    return "\n\n".join([ROLE, rules(trigger), "# Tools\n\n" + registry.spec(), REPLIES, FORMAT,
                        json.dumps(example(trigger), indent=2)])
