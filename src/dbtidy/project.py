"""A dbt project on disk: run dbt on it, and read the artifacts a build leaves under target/.

dbt runs in a subprocess, because dbt run in-process keeps the DuckDB file locked, and it gets
absolute paths, because a relative --target-path resolves against the project.

Every dbt command rewrites the manifest, and `dbt test` or `dbt ls` writes it without the
models' compiled SQL. So the dbt commands an agent's tools run write under LIVE instead.
"""

import json
import os
import subprocess
from pathlib import Path

LIVE = "target/live"


def dbt(args, project, db, target="target"):
    """Run a dbt command, such as ["test", "--select", "x"], on the project and its database.
    dbt writes its artifacts to target, a directory of the project; tools in a run pass LIVE, so
    that the build's artifacts stay as the build left them."""
    project = Path(project).resolve()
    return subprocess.run(
        ["dbt", "--no-use-colors", *args, "--project-dir", str(project), "--profiles-dir", str(project),
         "--target-path", str(project / target), "--log-path", str(project / "logs")],
        env={**os.environ, "DBTIDY_DB": str(db)}, capture_output=True, text=True, encoding="utf-8", errors="replace")


def describe(project, db):
    """Write target/catalog.json, the columns and types of every built relation. dbt compiles
    every node first, so the manifest also has each model's compiled SQL, whatever ran last:
    `dbt test` rewrites the manifest without it."""
    return dbt(["docs", "generate"], project, db)


def artifact(project, name, target="target"):
    return json.loads((Path(project) / target / name).read_text(encoding="utf-8"))


def manifest(project):
    return artifact(project, "manifest.json")


def columns(project):
    """Each built relation's column types from catalog.json, shaped as SQLGlot's schema:
    {database: {schema: {relation: {column: type}}}}."""
    found, catalog = {}, artifact(project, "catalog.json")
    for entry in [*catalog["nodes"].values(), *catalog["sources"].values()]:
        meta = entry["metadata"]
        found.setdefault(meta["database"], {}).setdefault(meta["schema"], {})[meta["name"]] = {
            name: column["type"] for name, column in entry["columns"].items()}
    return found
