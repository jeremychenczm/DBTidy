"""A dbt project on disk: run dbt on it, and read the artifacts a build leaves under target/.

dbt runs in a subprocess, because dbt run in-process keeps the DuckDB file locked, and it gets
absolute paths, because a relative --target-path resolves against the project.

Every dbt command rewrites the manifest, and `dbt test` or `dbt ls` writes it without the
models' compiled SQL. So the dbt commands an agent's tools run write under LIVE instead.

A pull request's logic-changed models are found here too, for the gate.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

LIVE = "target/live"
HOPS = 2  # how far downstream of a changed model its descendants count as changed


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


def modified(project, db, base):
    """The models dbt state comparison marks modified against the base project's build: new, or
    their SQL, config or a macro they call changed."""
    result = dbt(["ls", "--select", "state:modified", "--state", str(Path(base).resolve() / "target"),
                  "--resource-type", "model", "--output", "name", "--quiet"], project, db, LIVE)
    if result.returncode:
        raise RuntimeError(result.stdout[-2000:])
    return sorted(result.stdout.split())


def logic_changed(project, db, base):
    """The models whose logic a pull request may have changed: those dbt marks modified, those
    that read a project variable whose value changed (dbt does not compare variables), and their
    descendants up to HOPS downstream. It fails closed: a change to dbt_project.yml outside its
    vars marks every model."""
    found = modified(project, db, base)
    head = artifact(project, "manifest.json", LIVE)
    models = {uid: n for uid, n in head["nodes"].items() if n["resource_type"] == "model"}
    before, after = (yaml.safe_load((Path(p) / "dbt_project.yml").read_text(encoding="utf-8")) for p in (base, project))
    if {k: v for k, v in before.items() if k != "vars"} != {k: v for k, v in after.items() if k != "vars"}:
        return sorted(n["name"] for n in models.values())
    variables = {v for v in before["vars"].keys() | after["vars"].keys() if before["vars"].get(v) != after["vars"].get(v)}

    def reads(node):
        code = [node["raw_code"], *(head["macros"][m]["macro_sql"] for m in node["depends_on"]["macros"])]
        return any(re.search(rf"var\(\s*['\"]{v}['\"]", text) for v in variables for text in code)

    changed = {uid for uid, n in models.items() if n["name"] in found or reads(n)}
    frontier = set(changed)
    for _ in range(HOPS):
        frontier = {c for uid in frontier for c in head["child_map"][uid] if c in models} - changed
        changed |= frontier
    return sorted(models[uid]["name"] for uid in changed)
