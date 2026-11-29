"""Raw tools: the project's files and the pull request's diff, without the structure, briefs or
evidence IDs of the interface. They give the comparison condition the same information as the
interface, so the difference between the two conditions measures the interface itself.

Each run gets its own copy of the project. The file tools show it as its source files: dbt's
build output under target/ and logs/ is hidden.
"""

from pathlib import Path

from dbtidy.tools import Registry, Tool

HIDDEN = {"target", "logs", ".user.yml"}  # dbt's build output and its anonymous user id


def schema(**properties):
    """An arguments schema that takes exactly these properties, all required."""
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}


def tools(project, diff=None):
    """The raw tools for one run. A review passes the pull request's diff; an audit has none."""
    project = Path(project).resolve()

    def files():
        return [p for p in project.rglob("*") if p.is_file() and not HIDDEN & set(p.relative_to(project).parts)]

    def list_files():
        return "\n".join(sorted(p.relative_to(project).as_posix() for p in files()))

    def read_file(path):
        target = (project / path).resolve()
        if target not in files():
            raise ValueError(f"no file {path!r} in the project; list_files shows the paths")
        return target.read_text(encoding="utf-8")

    found = [
        Tool("list_files", "Every file in the dbt project, one path per line.", schema(), list_files),
        Tool("read_file", "A text file of the project, by its path from list_files.",
             schema(path={"type": "string"}), read_file),
    ]
    if diff is not None:
        found.append(Tool("read_diff", "The pull request's diff against the base project.", schema(),
                          lambda: diff))
    return Registry(found)
