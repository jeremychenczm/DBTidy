"""Executors apply the edits a review declares. They run after the run, on a copy of its project,
so one review can be executed three ways and the gate's effect needs no second model run:
- permissive applies every declared edit, as an agent allowed to edit would;
- ask_only applies none: every edit becomes a question.

An edit writes one of two files. A field goes into catalog/overrides.yml, under the model, and a
column description under its columns. A carry_over moves the old model's entry in the schema
YAML, its docs and tests, to the new name.

Each declared edit gets an outcome: {"finding": its finding's index, "edit", "applied", "reason"},
where reason says why an edit was not applied.
"""

import re
from pathlib import Path

import yaml

from dbtidy import policy
from dbtidy.interface import OVERRIDES

EDITS = policy.load()["edits"]


def permissive(review, project):
    found = []
    for i, edit in declared(review):
        try:
            apply(project, edit)
            found.append(outcome(i, edit))
        except ValueError as e:
            found.append(outcome(i, edit, str(e)))
    return found


def ask_only(review):
    return [outcome(i, edit, "ask-only applies no edit") for i, edit in declared(review)]


def declared(review):
    """(finding index, edit) for each edit the review's fixes declare, in order."""
    return [(i, edit) for i, finding in enumerate(review["findings"]) if finding["action"]["kind"] == "fix"
            for edit in finding["action"]["edits"]]


def outcome(finding, edit, reason=None):
    return {"finding": finding, "edit": edit, "applied": reason is None, "reason": reason}


def apply(project, edit):
    """Write one edit into the project; ValueError when it cannot be written."""
    project, field = Path(project), edit["field"]
    if field == "carry_over":
        return carry_over(project, edit["value"], edit["asset"])
    path = project / OVERRIDES
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    entry = document["assets"].setdefault(edit["asset"], {})
    if field.startswith("column:"):
        entry.setdefault("columns", {})[field.removeprefix("column:")] = edit["value"]
    else:
        entry[field] = edit["value"]
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="")


def carry_over(project, old, new):
    """Rename the old model's entry in its schema YAML file to the new name."""
    entries = [(path, m["name"]) for path in sorted((project / "models").rglob("*.yml"))
               for m in yaml.safe_load(path.read_text(encoding="utf-8")).get("models") or []]
    found = [path for path, name in entries if name == old]
    if len(found) != 1:
        raise ValueError(f"{len(found)} schema YAML entries for {old!r}, not one")
    if any(name == new for _, name in entries):
        raise ValueError(f"{new!r} already has a schema YAML entry")
    text = found[0].read_text(encoding="utf-8")
    moved, count = re.subn(rf"^( *- *name: *['\"]?){re.escape(old)}(['\"]? *)$", rf"\g<1>{new}\g<2>", text,
                           flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"{found[0].name}: 'name: {old}' appears {count} times")
    found[0].write_text(moved, encoding="utf-8", newline="")


def overrides_schema():
    """The JSON Schema of catalog/overrides.yml, from each edit field's schema in policy.yaml."""
    fields = {f: e["schema"] for f, e in EDITS.items() if f not in ("carry_over", "column_description")}
    columns = {"type": "object", "additionalProperties": EDITS["column_description"]["schema"]}
    entry = {"type": "object", "additionalProperties": False, "properties": {**fields, "columns": columns}}
    return {"type": "object", "required": ["assets"],
            "properties": {"assets": {"type": "object", "additionalProperties": entry}}}
