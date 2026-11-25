"""Build the fixture project, apply episode edits to copies of it, and fingerprint the results."""

import hashlib
import importlib.util
import json
import os
import random
import shutil
import subprocess
from pathlib import Path

import duckdb

ROOT = Path(__file__).parent.parent
FIXTURE = ROOT / "eval" / "fixture"
RUNS = ROOT / ".runs"
DB = "parcels.duckdb"

# Evaluation files and build output that are not part of the dbt project an agent sees.
NOT_PROJECT = shutil.ignore_patterns("generate.py", "leak_check.py", "__pycache__", "target", "logs",
                                     "*.duckdb", "*.duckdb.wal", "*.csv", ".user.yml")


def copy_fixture(dst):
    shutil.copytree(FIXTURE, dst, ignore=NOT_PROJECT)


def fixture_hash():
    digest = hashlib.sha256()
    for path in sorted(FIXTURE.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".csv", ".duckdb", ".wal"):
            digest.update(path.relative_to(FIXTURE).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def load_generator():
    spec = importlib.util.spec_from_file_location("generate", FIXTURE / "generate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def apply(project, edits):
    """Apply edits in order. A replace must match exactly once, so a stale snippet fails loudly."""
    for edit in edits:
        path = project / edit["file"]
        if "create" in edit:
            if path.exists():
                raise ValueError(f"{edit['file']} already exists")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(edit["create"], encoding="utf-8", newline="")
        elif "rename_to" in edit:
            path.rename(project / edit["rename_to"])
        elif edit.get("delete"):
            path.unlink()
        else:
            text = path.read_text(encoding="utf-8")
            count = text.count(edit["replace"])
            if count != 1:
                raise ValueError(f"{edit['file']}: {edit['replace']!r} matches {count} times")
            path.write_text(text.replace(edit["replace"], edit["with"]), encoding="utf-8", newline="")


def dbt(command, project, db):
    project = Path(project).resolve()  # dbt resolves a relative --target-path against the project
    return subprocess.run(
        ["dbt", *command, "--project-dir", str(project), "--profiles-dir", str(project),
         "--target-path", str(project / "target"), "--log-path", str(project / "logs")],
        env={**os.environ, "DBTIDY_DB": str(db)}, capture_output=True, text=True, encoding="utf-8", errors="replace")


def build_base(dest):
    """Copy the fixture to dest/project, generate its seeds and run dbt build into dest/parcels.duckdb."""
    project = dest / "project"
    copy_fixture(project)
    generator = load_generator()
    generator.write(generator.generate(random.Random(generator.SEED)), project / "seeds")
    return dbt(["build"], project, dest / DB)


def cached_base():
    """The base build under .runs/base, rebuilt only when the fixture changes."""
    base, stamp = RUNS / "base", fixture_hash()
    if (base / "stamp").exists() and (base / "stamp").read_text() == stamp:
        return base
    shutil.rmtree(base, ignore_errors=True)
    result = build_base(base)
    if result.returncode:
        raise RuntimeError("base build failed:\n" + result.stdout[-3000:])
    (base / "stamp").write_text(stamp)
    return base


def manifest(project):
    return json.loads((project / "target" / "manifest.json").read_text(encoding="utf-8"))


def models(project):
    return {n["name"] for n in manifest(project)["nodes"].values() if n["resource_type"] == "model"}


def failed_tests(project):
    results = json.loads((project / "target" / "run_results.json").read_text(encoding="utf-8"))["results"]
    return {r["unique_id"].split(".")[2] for r in results
            if r["unique_id"].startswith("test.") and r["status"] in ("fail", "error")}


def materialize(base, edits, dest):
    """Head of an episode: the base project and database copied to dest, edits applied, rebuilt.

    Returns the dbt run result and the set of failing tests (empty when the run failed).
    Relations that no longer belong to the project (a renamed model's old table) are dropped.
    """
    project, db = dest / "project", dest / DB
    shutil.copytree(base / "project", project, ignore=shutil.ignore_patterns("target", "logs"))
    shutil.copyfile(base / DB, db)
    apply(project, edits)
    run = dbt(["run"], project, db)
    if run.returncode:
        return run, set()
    dbt(["test"], project, db)
    failed = failed_tests(project)
    keep = {n["name"] for n in manifest(project)["nodes"].values() if n["resource_type"] in ("model", "seed")}
    with duckdb.connect(str(db)) as con:
        for name, kind in con.execute(
                "select table_name, table_type from information_schema.tables where table_schema = 'main'").fetchall():
            if name not in keep:
                con.execute(f'drop {"view" if kind == "VIEW" else "table"} "{name}"')
    return run, failed


def duplicate_keys(db, name, columns):
    """How many key values occur on more than one row."""
    keys = ", ".join(columns)
    with duckdb.connect(str(db), read_only=True) as con:
        return con.execute(f'select count(*) from (select {keys} from "{name}" '
                           f'group by {keys} having count(*) > 1)').fetchone()[0]


def fingerprints(db, names):
    """Order-independent fingerprint of each relation: row count plus two hashes over whole rows."""
    with duckdb.connect(str(db), read_only=True) as con:
        return {name: con.execute(
            f'select count(*), bit_xor(hash(t)), sum(hash(t) % 1000003) from "{name}" t').fetchone()
            for name in names}
