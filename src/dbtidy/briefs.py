"""What the briefs say: the first overview of a review or an audit, built by the interface from
the same docs, facts and test results its tools return.

A review's change brief shows what changed as differences: each changed value under its dotted
path, such as `monthly.measures.charges` in a model's facts, with its base and head values.
Facts are shown compactly, without empty entries and without the output columns of CTEs, which
the final select's columns summarize.
"""


def changes(base, head, path=()):
    """{dotted path: {"base", "head"}} for every value that differs between two nested dicts. A
    key only one side has is one change, with None on the other side."""
    if isinstance(base, dict) and isinstance(head, dict):
        found = {}
        for key in {**base, **head}:
            found |= changes(base.get(key), head.get(key), (*path, str(key)))
        return found
    return {} if base == head else {".".join(path): {"base": base, "head": head}}


def compact(facts):
    return {scope: {key: value for key, value in found.items() if value and (scope == "main" or key != "columns")}
            for scope, found in facts.items()}
