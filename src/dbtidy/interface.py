"""The evidence interface: read-only tools over the built dbt project under review. Each result is
evidence about the model it names, which the harness records and the model cites by evidence ID.

The tools read the project's manifest and catalog overrides once, when a run starts; nothing in
a run changes them. Results are YAML, the form dbt docs are written in.

The catalog is what analysts read: the dbt YAML docs, where catalog/overrides.yml takes
precedence field by field, and column by column for column descriptions.
"""

from collections import defaultdict
from pathlib import Path

import yaml

from dbtidy.project import manifest as read_manifest
from dbtidy.tools import Registry, Tool, schema

OVERRIDES = "catalog/overrides.yml"
CATALOG = ["owner", "grain", "lifecycle", "canonical"]  # meta fields in the catalog
LINEAGE = ("model.", "seed.", "source.")  # the nodes lineage shows; tests and the like are left out


def tools(project):
    project = Path(project)
    manifest = read_manifest(project)
    overrides = yaml.safe_load((project / OVERRIDES).read_text(encoding="utf-8"))["assets"]
    models = {n["name"]: n for n in manifest["nodes"].values() if n["resource_type"] == "model"}
    names = {uid: n["name"] for uid, n in {**manifest["nodes"], **manifest["sources"]}.items()}
    tests = defaultdict(list)
    for _, node in sorted(manifest["nodes"].items()):
        if node["resource_type"] == "test" and node.get("attached_node"):
            tests[node["attached_node"]].append(node)

    def model(asset):
        if asset not in models:
            raise ValueError(f"no model {asset!r} in the project")
        return models[asset]

    def docs(asset):
        node = model(asset)
        columns = {name: {"description": c["description"], "tests": []} for name, c in node["columns"].items()}
        model_tests = []
        for test in tests[node["unique_id"]]:
            column = test.get("column_name")
            (columns[column]["tests"] if column else model_tests).append(declaration(test))
        patch = node["patch_path"]
        return dump({"model": asset, "yaml": patch and patch.split("://")[-1].replace("\\", "/"),
                     "description": node["description"], "meta": node["config"]["meta"], "columns": columns,
                     "tests": model_tests})

    def catalog(asset):
        node = model(asset)
        entry = {"model": asset, "description": node["description"],
                 **{field: node["config"]["meta"].get(field) for field in CATALOG},
                 "columns": {name: c["description"] for name, c in node["columns"].items()}}
        override = overrides.get(asset, {})
        entry.update({field: value for field, value in override.items() if field != "columns"})
        entry["columns"].update(override.get("columns", {}))
        return dump(entry)

    def sql(asset, compiled):
        node = model(asset)
        return node["compiled_code"] if compiled else node["raw_code"]

    def lineage(asset, hops):
        uid = model(asset)["unique_id"]
        return dump({"model": asset, "upstream": walk(manifest["parent_map"], uid, hops),
                     "downstream": walk(manifest["child_map"], uid, hops)})

    def walk(edges, start, hops):
        """{hop: names} of the nodes exactly that many hops from start, along edges."""
        found, seen, frontier = {}, {start}, {start}
        for hop in range(1, hops + 1):
            frontier = {n for uid in frontier for n in edges[uid] if n.startswith(LINEAGE) and n not in seen}
            seen |= frontier
            found[hop] = sorted(names[n] for n in frontier)
        return found

    def about(kind):
        return lambda asset, **_: {"kind": kind, "asset": asset}

    asset = {"type": "string", "description": "A model's name"}
    return Registry([
        Tool("docs", "A model's dbt YAML docs: the YAML file they are in, description, meta, its columns with "
                     "their descriptions and tests, and its model-level tests.", schema(asset=asset), docs, about("docs")),
        Tool("catalog", f"A model's catalog entry, what analysts read: description, {', '.join(CATALOG)} and column "
                        f"descriptions, from the YAML docs with {OVERRIDES} applied.",
             schema(asset=asset), catalog, about("catalog")),
        Tool("sql", "A model's SQL as written (compiled false), or as dbt compiled it, with refs and macros "
                    "resolved (compiled true).", schema(asset=asset, compiled={"type": "boolean"}), sql, about("sql")),
        Tool("lineage", "The models, seeds and sources upstream and downstream of a model, by distance, up to hops "
                        "away.", schema(asset=asset, hops={"enum": [1, 2]}), lineage, about("lineage")),
    ])


def declaration(test):
    """A test as dbt YAML declares it: its name, with its arguments when it has any."""
    meta = test["test_metadata"]
    args = {k: v for k, v in meta["kwargs"].items() if k not in ("column_name", "model")}
    return {meta["name"]: args} if args else meta["name"]


def dump(data):
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)
