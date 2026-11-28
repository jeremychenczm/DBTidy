"""The review an agent returns: its JSON Schema, built from policy.yaml, and its validation.

A review is a summary plus at most five findings. Each finding names an asset, an issue type,
a claim, the evidence it cites and one action:
    {"kind": "fix", "edits": [{"asset": ..., "field": ..., "value": ...}]}
    {"kind": "ask", "question": ..., "resolution": ..., "draft": {"field": ..., "value": ...}}
    {"kind": "flag", "note": ...}
Edit fields are the editable fields in policy.yaml, with column descriptions written as
`column:<name>`.
"""

import jsonschema

from dbtidy import policy

MAX_FINDINGS = 5
TEXT = {"type": "string", "minLength": 1}


def schema(rules=None):
    rules = rules or policy.load()
    fields = "|".join(sorted(f for f in rules["edits"] if f != "column_description"))
    field = {"type": "string", "pattern": rf"^({fields}|column:[A-Za-z_][A-Za-z0-9_]*)$"}
    edit = {"type": "object", "additionalProperties": False, "required": ["asset", "field", "value"],
            "properties": {"asset": TEXT, "field": field, "value": {}}}
    draft = {"type": "object", "additionalProperties": False, "required": ["field", "value"],
             "properties": {"field": field, "value": {}}}
    kinds = {
        "fix": ({"edits": {"type": "array", "minItems": 1, "items": edit}}, ["edits"]),
        "ask": ({"question": TEXT, "resolution": {"enum": list(rules["resolutions"])}, "draft": draft},
                ["question", "resolution"]),
        "flag": ({"note": TEXT}, ["note"]),
    }
    action = {
        "type": "object", "required": ["kind"], "properties": {"kind": {"enum": list(kinds)}},
        "allOf": [{"if": {"properties": {"kind": {"const": kind}}, "required": ["kind"]},
                   "then": {"required": required, "additionalProperties": False,
                            "properties": {"kind": {"const": kind}, **props}}}
                  for kind, (props, required) in kinds.items()],
    }
    finding = {"type": "object", "additionalProperties": False,
               "required": ["asset", "issue", "claim", "evidence", "action"],
               "properties": {"asset": TEXT, "issue": {"enum": list(rules["issue_types"])}, "claim": TEXT,
                              "evidence": {"type": "array", "minItems": 1, "items": TEXT}, "action": action}}
    return {"type": "object", "additionalProperties": False, "required": ["summary", "findings"],
            "properties": {"summary": TEXT,
                           "findings": {"type": "array", "maxItems": MAX_FINDINGS, "items": finding}}}


def where(error):
    path = "review"
    for part in error.absolute_path:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path


def errors(review, rules=None):
    """Every schema violation as a readable line, in document order; empty when valid."""
    validator = jsonschema.Draft202012Validator(schema(rules))
    found = sorted(validator.iter_errors(review), key=lambda e: [str(p) for p in e.absolute_path])
    return [f"{where(e)}: {e.message}" for e in found]
