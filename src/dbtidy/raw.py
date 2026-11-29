"""Raw tools: the project's files, the pull request's diff, read-only SQL and a few dbt commands,
without the structure, briefs or evidence IDs of the interface. They give the comparison
condition the same information as the interface, so the difference between the two conditions
measures the interface itself.

Each run gets its own copy of the project and its database. The file tools show the project as
its source files: dbt's build output under target/ and logs/ is hidden. SQL runs on a read-only
connection that cannot touch the file system, and dbt only parses, compiles, lists and tests.
A finding cites the files it read, and the diff, by path.
"""

import csv
import io
import os
import subprocess
from pathlib import Path

import duckdb

from dbtidy.tools import Registry, Tool

HIDDEN = {"target", "logs", ".user.yml"}  # dbt's build output and its anonymous user id
DIFF = "pr.diff"  # the path the diff is cited by
MAX_ROWS = 200
COMMANDS = ["parse", "compile", "ls", "test"]


def schema(**properties):
    """An arguments schema that takes exactly these properties, all required."""
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}


def tools(project, db, diff=None):
    """The raw tools for one run. A review passes the pull request's diff; an audit has none."""
    project = Path(project).resolve()

    def files():
        return [p for p in project.rglob("*") if p.is_file() and not HIDDEN & set(p.relative_to(project).parts)]

    def relative(path):
        return (project / path).resolve().relative_to(project).as_posix()

    def list_files():
        return "\n".join(sorted(relative(p) for p in files()))

    def read_file(path):
        target = (project / path).resolve()
        if target not in files():
            raise ValueError(f"no file {path!r} in the project; list_files shows the paths")
        return target.read_text(encoding="utf-8")

    def query(sql):
        with duckdb.connect(str(db), read_only=True, config={"enable_external_access": False}) as con:
            cursor = con.execute(sql)
            rows = cursor.fetchmany(MAX_ROWS + 1)
            names = [d[0] for d in cursor.description]
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows([names, *rows[:MAX_ROWS]])
        return out.getvalue() + (f"[showing the first {MAX_ROWS} rows]" if len(rows) > MAX_ROWS else "")

    def dbt(command, select=None):
        argv = ["dbt", "--no-use-colors", command, "--project-dir", str(project), "--profiles-dir", str(project),
                "--target-path", str(project / "target"), "--log-path", str(project / "logs")]
        result = subprocess.run(argv + (["--select", select] if select else []), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", env={**os.environ, "DBTIDY_DB": str(db)})
        return result.stdout + result.stderr

    found = [
        Tool("list_files", "Every file in the dbt project, one path per line.", schema(), list_files),
        Tool("read_file", "A text file of the project, by its path from list_files.",
             schema(path={"type": "string"}), read_file, lambda path: {"kind": "file", "path": relative(path)}),
        Tool("query", f"Run read-only DuckDB SQL on the project's built tables. Returns CSV with a header "
                      f"row, at most {MAX_ROWS} rows.", schema(sql={"type": "string"}), query),
        Tool("dbt", "Run dbt on the project and return its output: parse, compile, ls, or test (the declared "
                    "tests, on the built tables). select is a dbt --select expression, for every command but parse.",
             {"type": "object", "additionalProperties": False, "required": ["command"],
              "properties": {"command": {"enum": COMMANDS}, "select": {"type": "string"}}}, dbt),
    ]
    if diff is not None:
        found.append(Tool("read_diff", f"The pull request's diff against the base project. Cite it as {DIFF}.",
                          schema(), lambda: diff, lambda: {"kind": "file", "path": DIFF}))
    return Registry(found)
