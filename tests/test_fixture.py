"""The parcel-network fixture is clean: it builds, and its docs, registry, SQL and tables agree."""

import random
from pathlib import Path

import duckdb
import pytest
import yaml

from dbtidy import project
from dbtidy.facts import facts
from eval import workspace

ROOT = Path(__file__).parent.parent
FIXTURE = workspace.FIXTURE
REGISTRY = yaml.safe_load((ROOT / "eval" / "registry" / "claims.yml").read_text(encoding="utf-8"))["models"]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fixture")
    result = workspace.build_base(tmp)
    return result, workspace.manifest(tmp / "project"), tmp / workspace.DB, project.columns(tmp / "project")


def models(manifest):
    return {n["name"]: n for n in manifest["nodes"].values() if n["resource_type"] == "model"}


def folder_owner(path):
    owners = yaml.safe_load((FIXTURE / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["folder_owners"]
    folder = str(Path(path).parent.relative_to("models").as_posix())
    match = max((f for f in owners if folder == f or folder.startswith(f + "/")), key=len)
    return owners[match]


def test_build_passes(built):
    result = built[0]
    assert result.returncode == 0, result.stdout[-3000:]
    assert "WARN=0" in result.stdout


def test_registry_covers_every_model(built):
    assert set(models(built[1])) == set(REGISTRY)


def test_meta_matches_registry_and_folder_owner(built):
    for name, node in models(built[1]).items():
        meta, claims = node["config"]["meta"], REGISTRY[name]
        for key in ("owner", "grain", "lifecycle", "canonical"):
            assert meta[key] == claims[key], (name, key)
        assert meta["owner"] == folder_owner(node["original_file_path"]), name


def test_facts_find_the_registered_filters(built):
    _, manifest, _, columns = built
    for name, node in models(manifest).items():
        found = facts(node["compiled_code"], columns)
        assert {scope: f["filters"] for scope, f in found.items() if f["filters"]} == REGISTRY[name]["filters"], name


def test_claim_phrases_appear_in_descriptions(built):
    for name, node in models(built[1]).items():
        for claim, phrase in REGISTRY[name]["claims"].items():
            assert phrase in node["description"], (name, claim)


def test_every_grain_has_a_uniqueness_test(built):
    manifest = built[1]
    covered = set()
    for node in manifest["nodes"].values():
        meta = node.get("test_metadata") or {}
        if meta.get("name") == "unique":
            covered.add((node["attached_node"], (node["column_name"],)))
        elif meta.get("name") == "unique_combination":
            covered.add((node["attached_node"], tuple(meta["kwargs"]["columns"])))
    for name, node in models(manifest).items():
        assert (node["unique_id"], tuple(REGISTRY[name]["grain"])) in covered, name


def test_every_output_column_is_documented(built):
    _, manifest, db, _ = built
    with duckdb.connect(str(db), read_only=True) as con:
        for name, node in models(manifest).items():
            actual = {row[0] for row in con.execute(f"describe {name}").fetchall()}
            documented = {c for c, spec in node["columns"].items() if spec.get("description")}
            assert actual == documented, name


def test_catalog_has_every_relation_with_its_column_types(built):
    _, _, db, columns = built
    with duckdb.connect(str(db), read_only=True) as con:
        rows = con.execute("select table_name, column_name, data_type from information_schema.columns").fetchall()
    tables = {}
    for table, column, kind in rows:
        tables.setdefault(table, {})[column] = kind
    assert columns == {"parcels": {"main": tables}}


def test_the_catalog_build_compiles_every_model_after_a_test_run(built):
    """A head build runs dbt test last, which rewrites the manifest without the models' SQL."""
    _, _, db, _ = built
    path = db.parent / "project"
    workspace.dbt(["test"], path, db)
    project.describe(path, db)
    assert all(node.get("compiled_code") for node in models(workspace.manifest(path)).values())


def test_generator_is_deterministic():
    generator = workspace.load_generator()
    first = generator.generate(random.Random(generator.SEED))
    second = generator.generate(random.Random(generator.SEED))
    assert first == second
