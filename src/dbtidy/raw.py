"""Raw tools: the project's files, the pull request's diff, read-only SQL and a few dbt commands,
without the structure, briefs or evidence IDs of the interface. They give the comparison
condition the same information as the interface, so the difference between the two conditions
measures the interface itself.

Each run gets its own copy of the project and its database. The file tools show the project as
its source files: dbt's build output under target/ and logs/ is hidden. A file is read up to
MAX_LINES lines, so a large seed file cannot flood the context. SQL runs on a read-only
connection that cannot touch the file system, and dbt only parses, compiles, lists and tests.
A finding cites the files it read, and the diff, by path.

The evidence interface reads files and runs SQL with the same functions.
"""

import csv
import io
from pathlib import Path

import duckdb

from dbtidy.project import LIVE
from dbtidy.project import dbt as run_dbt
from dbtidy.tools import Registry, Tool, schema

HIDDEN = {"target", "logs", ".user.yml"}  # dbt's build output and its anonymous user id
DIFF = "pr.diff"  # the path the diff is cited by
MAX_ROWS = 200
MAX_LINES = 500
COMMANDS = ["parse", "compile", "ls", "test"]


def files(project):
    return [p for p in project.rglob("*") if p.is_file() and not HIDDEN & set(p.relative_to(project).parts)]


def relative(project, path):
    return (project / path).resolve().relative_to(project).as_posix()


def read(project, path):
    """A source file of the resolved project directory, at most MAX_LINES lines of it."""
    target = (project / path).resolve()
    if target not in files(project):
        raise ValueError(f"no file {path!r} in the project")
    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(lines[:MAX_LINES]) + (
        f"[showing the first {MAX_LINES} of {len(lines)} lines]" if len(lines) > MAX_LINES else "")


def connect(db):
    """A read-only connection that cannot touch the file system. One thread keeps results, and
    a seeded sample, the same from run to run."""
    return duckdb.connect(str(db), read_only=True, config={"enable_external_access": False, "threads": 1})


def query(db, sql):
    with connect(db) as con:
        cursor = con.execute(sql)
        rows = cursor.fetchmany(MAX_ROWS + 1)
        names = [d[0] for d in cursor.description]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([names, *rows[:MAX_ROWS]])
    return out.getvalue() + (f"[showing the first {MAX_ROWS} rows]" if len(rows) > MAX_ROWS else "")


def tools(project, db, diff=None):
    """The raw tools for one run. A review passes the pull request's diff; an audit has none."""
    project = Path(project).resolve()

    def dbt(command, select=None):
        result = run_dbt([command, *(["--select", select] if select else [])], project, db, LIVE)
        return result.stdout + result.stderr

    found = [
        Tool("list_files", "Every file in the dbt project, one path per line.", schema(),
             lambda: "\n".join(sorted(relative(project, p) for p in files(project)))),
        Tool("read_file", f"A text file of the project, by its path from list_files, at most {MAX_LINES} lines.",
             schema(path={"type": "string"}), lambda path: read(project, path),
             lambda path: {"kind": "file", "path": relative(project, path)}),
        Tool("query", f"Run read-only DuckDB SQL on the project's built tables. Returns CSV with a header "
                      f"row, at most {MAX_ROWS} rows.", schema(sql={"type": "string"}), lambda sql: query(db, sql)),
        Tool("dbt", "Run dbt on the project and return its output: parse, compile, ls, or test (the declared "
                    "tests, on the built tables). select is a dbt --select expression, for every command but parse.",
             {"type": "object", "additionalProperties": False, "required": ["command"],
              "properties": {"command": {"enum": COMMANDS}, "select": {"type": "string"}}}, dbt),
    ]
    if diff is not None:
        found.append(Tool("read_diff", f"The pull request's diff against the base project. Cite it as {DIFF}.",
                          schema(), lambda: diff, lambda: {"kind": "file", "path": DIFF}))
    return Registry(found)
