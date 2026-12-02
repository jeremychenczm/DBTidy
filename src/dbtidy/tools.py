"""Tools an agent can call. Each has a name, a description, a JSON Schema for its arguments
object, and a function that returns text. A tool whose results are evidence also says, from the
same arguments, what a result is: the kind, asset and path the evidence log records. The
registry renders the specs for the prompt, checks arguments before anything runs, and turns a
tool's exception into a failed result."""

import json
from dataclasses import dataclass
from typing import Callable

import jsonschema


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: dict
    run: Callable[..., str]
    evidence: Callable[..., dict] | None = None  # {"kind", "asset"?, "path"?} of a result
    limit: int | None = None  # characters of a result the model sees; None: the harness default


def schema(**properties):
    """An arguments schema that takes exactly these properties, all required."""
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}


class Registry:
    def __init__(self, tools):
        self.tools = {t.name: t for t in tools}
        for t in tools:
            if t.args.get("type") != "object" or t.args.get("additionalProperties") is not False:
                raise ValueError(f"{t.name}: arguments must be an object schema with additionalProperties false")
            jsonschema.Draft202012Validator.check_schema(t.args)

    def spec(self):
        """The tool list as the model sees it: one block per tool."""
        return "\n\n".join(f"{t.name}: {t.description}\nargs: {json.dumps(t.args, sort_keys=True)}"
                           for t in self.tools.values())

    def check(self, name, args):
        """Readable problems with a call, empty when it may run."""
        if name not in self.tools:
            return [f"unknown tool {name!r}; available: {', '.join(sorted(self.tools))}"]
        validator = jsonschema.Draft202012Validator(self.tools[name].args)
        found = sorted(validator.iter_errors(args), key=lambda e: [str(p) for p in e.absolute_path])
        return [f"args{''.join(f'.{p}' for p in e.absolute_path)}: {e.message}" for e in found]

    def call(self, name, args):
        """(ok, text). A tool that raises gives ok false and the error, so the run continues."""
        try:
            return True, str(self.tools[name].run(**args))
        except Exception as error:  # a failing tool is reported to the model, not fatal to the run
            return False, f"{type(error).__name__}: {error}"
