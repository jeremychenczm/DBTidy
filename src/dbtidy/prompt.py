"""What the model is told about the rules, rendered from policy.yaml so that the prompt, the gate
and the scorer never disagree. Every condition gets the same rules text for a trigger."""

from dbtidy import policy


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
        "that show it. Evidence comes in three kinds:\n"
        + lines((kind, ", ".join(sources)) for kind, sources in p["evidence"].items())
        + "\n\nA missing_metadata finding cites at least one item about the model. Every other finding "
        "says that documentation disagrees with code or data, so it cites at least one doc item about "
        "the model and at least one code or data item.")
    return "\n\n".join(sections)
