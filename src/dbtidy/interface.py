"""The evidence interface: read-only tools over the built dbt project under review and its
database. Each result is evidence, which the harness records and the model cites by evidence ID;
a file read is cited by its path, as with the raw tools.

The tools read the build artifacts (manifest, catalog.json) and the catalog overrides once, when
a run starts; the dbt commands run_tests and the briefs run write elsewhere (project.LIVE).
Results are YAML, the form dbt docs are written in, except query's CSV and the files read_file
returns.

The catalog is what analysts read: the dbt YAML docs, where catalog/overrides.yml takes
precedence field by field, and column by column for column descriptions.

A review passes the base project, whose build artifacts give the facts and docs before the
change, and gets change_brief; an audit gets audit_brief.
"""

from collections import Counter, defaultdict
from pathlib import Path

import yaml

from dbtidy import raw
from dbtidy.briefs import changes, compact
from dbtidy.facts import facts as extract
from dbtidy.project import LIVE, artifact, dbt
from dbtidy.project import columns as column_types
from dbtidy.project import manifest as read_manifest
from dbtidy.tools import Registry, Tool, schema

OVERRIDES = "catalog/overrides.yml"
CATALOG = ["owner", "grain", "lifecycle", "canonical"]  # meta fields in the catalog
LINEAGE = ("model.", "seed.", "source.")  # the nodes lineage shows; tests and the like are left out
SAMPLE, SEED = 10_000, 0  # profile reads at most SAMPLE rows, a sample drawn with SEED
BRIEF_HOPS = 2  # how far downstream of a modified model the change brief looks
BRIEF_LIMIT = 16_000  # characters of a brief the model sees: an audit brief of seven models is about 13,000


def tools(project, db, base=None):
    """The interface for one run. A review passes the base project's directory; an audit has none."""
    project = Path(project).resolve()
    manifest = read_manifest(project)
    overrides = read_overrides(project)
    current = built(manifest)
    documents = documented(manifest)
    sides = {"head": (current, column_types(project))}
    if base:
        base = Path(base).resolve()
        sides["base"] = (built(read_manifest(base)), column_types(base))
    names = {uid: n["name"] for uid, n in {**manifest["nodes"], **manifest["sources"]}.items()}

    def model(asset):
        if asset not in current:
            raise ValueError(f"no model {asset!r} in the project")
        return current[asset]

    def docs(asset):
        model(asset)
        return dump({"model": asset, **documents[asset]})

    def entry(asset):
        node = model(asset)
        found = {"description": node["description"], **{field: node["config"]["meta"].get(field) for field in CATALOG},
                 "columns": {name: c["description"] for name, c in node["columns"].items()}}
        override = overrides.get(asset, {})
        found.update({field: value for field, value in override.items() if field != "columns"})
        found["columns"].update(override.get("columns", {}))
        return found

    def catalog(asset):
        return dump({"model": asset, **entry(asset)})

    def sql(asset, compiled):
        node = model(asset)
        return node["compiled_code"] if compiled else node["raw_code"]

    def facts_at(asset, side):
        found, types = sides[side]
        if asset not in found:
            raise ValueError(f"no model {asset!r} at {side}")
        return extract(found[asset]["compiled_code"], types)

    def facts(asset, side):
        return dump({"model": asset, "side": side, "scopes": facts_at(asset, side)})

    def profile(asset, columns):
        relation = model(asset)["relation_name"]
        picked = ", ".join('"' + c.replace('"', '""') + '"' for c in columns)
        with raw.connect(db) as con:
            total = con.execute(f"select count(*) from {relation}").fetchone()[0]
            rows = con.execute(f"select {picked} from {relation} "
                               f"using sample reservoir({SAMPLE} rows) repeatable ({SEED})").fetchall()
        return dump({"model": asset, "rows": total, "profiled": len(rows),
                     "columns": {c: stats([r[i] for r in rows]) for i, c in enumerate(columns)},
                     "duplicates": sum(n > 1 for n in Counter(rows).values())})

    def test_results(assets):
        """Run dbt test on the models, and each test's result, with the model it belongs to."""
        result = dbt(["test", "--select", *assets], project, db, LIVE)
        if result.returncode > 1:  # dbt itself failed, and run_results.json may be stale
            raise RuntimeError(result.stdout[-2000:])
        found = []
        for r in sorted(artifact(project, "run_results.json", LIVE)["results"], key=lambda r: r["unique_id"]):
            test = manifest["nodes"][r["unique_id"]]
            found.append({"model": names[test["attached_node"]], "column": test.get("column_name"),
                          "test": declaration(test), "status": r["status"], "failures": r["failures"],
                          **({"message": r["message"]} if r["status"] == "error" else {})})
        return found

    def run_tests(asset):
        model(asset)
        return dump({"model": asset, "tests": test_results([asset])})

    def lineage(asset, hops):
        uid = model(asset)["unique_id"]
        return dump({"model": asset, "upstream": walk(manifest["parent_map"], {uid}, hops),
                     "downstream": walk(manifest["child_map"], {uid}, hops)})

    def walk(edges, starts, hops):
        """{hop: names} of the nodes exactly that many hops from the starts, along edges."""
        found, seen, frontier = {}, set(starts), set(starts)
        for hop in range(1, hops + 1):
            frontier = {n for uid in frontier for n in edges[uid] if n.startswith(LINEAGE) and n not in seen}
            seen |= frontier
            found[hop] = sorted(names[n] for n in frontier)
        return found

    def change_brief():
        result = dbt(["ls", "--select", "state:modified", "--state", str(base / "target"), "--resource-type", "model",
                      "--output", "name", "--quiet"], project, db, LIVE)
        if result.returncode:
            raise RuntimeError(result.stdout[-2000:])
        modified = sorted(result.stdout.split())
        old = sides["base"][0]
        old_documents, old_overrides = documented(read_manifest(base)), read_overrides(base)

        def change(asset):
            if asset not in old:
                return {"new": True, "facts": compact(facts_at(asset, "head")), "docs": documents[asset]}
            return {"facts": changes(compact(facts_at(asset, "base")), compact(facts_at(asset, "head"))) or "unchanged"}

        downstream = walk(manifest["child_map"], {current[m]["unique_id"] for m in modified}, BRIEF_HOPS)
        return dump({
            "modified": {m: change(m) for m in modified},
            "downstream": {m: {"hop": hop, **change(m)} for hop, found in downstream.items()
                           for m in found if m in current},
            "removed": sorted(set(old) - set(current)),
            "docs": {m: found for m in sorted(set(old) & set(current))
                     if (found := changes(old_documents[m], documents[m]))},
            "overrides": changes(old_overrides, overrides),
        })

    def audit_brief(models):
        for asset in models:
            model(asset)
        results = test_results(models)
        return dump({asset: {**entry(asset), "facts": compact(facts_at(asset, "head")),
                             "tests": [{k: v for k, v in r.items() if k != "model"} for r in results
                                       if r["model"] == asset]}
                     for asset in models})

    def about(kind):
        return lambda asset, **_: {"kind": kind, "asset": asset}

    asset = {"type": "string", "description": "A model's name"}
    found = [
        Tool("docs", "A model's dbt YAML docs: the YAML file they are in, description, meta, its columns with "
                     "their descriptions and tests, and its model-level tests.", schema(asset=asset), docs, about("docs")),
        Tool("catalog", f"A model's catalog entry, what analysts read: description, {', '.join(CATALOG)} and column "
                        f"descriptions, from the YAML docs with {OVERRIDES} applied.",
             schema(asset=asset), catalog, about("catalog")),
        Tool("sql", "A model's SQL as written (compiled false), or as dbt compiled it, with refs and macros "
                    "resolved (compiled true).", schema(asset=asset, compiled={"type": "boolean"}), sql, about("sql")),
        Tool("facts", "Structural facts of a model's compiled SQL, for each CTE and for the final select (main): "
                      "sources, filters, joins, grouping, measures (the computed columns, with CASE and COALESCE "
                      "folded) and output columns. side head is the project under review"
                      + (", base the project before the pull request." if base else "."),
             schema(asset=asset, side={"enum": sorted(sides)}), facts, about("facts")),
        Tool("lineage", "The models, seeds and sources upstream and downstream of a model, by distance, up to hops "
                        "away.", schema(asset=asset, hops={"enum": [1, 2]}), lineage, about("lineage")),
        Tool("profile", f"Profile columns of a model's built table: for each column its nulls, distinct values, min "
                        f"and max, and duplicates, the values of the columns taken together that occur on more than "
                        f"one row. A table over {SAMPLE:,} rows is profiled on a fixed random sample of {SAMPLE:,} "
                        f"(profiled); rows is the full count. query checks the whole table.",
             schema(asset=asset, columns={"type": "array", "items": {"type": "string"}, "minItems": 1}),
             profile, about("profile")),
        Tool("run_tests", "Run the dbt tests on a model's built table, including tests on other models that reference "
                          "it, and return each test's model, column, declaration, status and failing rows.",
             schema(asset=asset), run_tests, about("tests")),
        Tool("query", f"Run read-only DuckDB SQL on the project's built tables. Returns CSV with a header row, at "
                      f"most {raw.MAX_ROWS} rows.", schema(sql={"type": "string"}), lambda sql: raw.query(db, sql),
             lambda sql: {"kind": "query"}),
        Tool("read_file", f"A text file of the project by its path, such as dbt_project.yml or the YAML file docs "
                          f"names, at most {raw.MAX_LINES} lines.", schema(path={"type": "string"}),
             lambda path: raw.read(project, path), lambda path: {"kind": "file", "path": raw.relative(project, path)}),
    ]
    if base:
        found.insert(0, Tool(
            "change_brief", f"What the pull request changed. modified: the models dbt state comparison marks modified, "
                            f"with how their SQL facts changed (new models show their facts and docs); downstream: "
                            f"the models up to {BRIEF_HOPS} hops downstream of them, with the same; removed: models "
                            f"the pull request deleted; docs and overrides: the YAML docs, tests and catalog "
                            f"overrides it changed. A change shows the base and head values under its path.",
            schema(), change_brief, lambda: {"kind": "brief"}, BRIEF_LIMIT))
    else:
        found.insert(0, Tool(
            "audit_brief", "Each model's catalog entry (its documented claims), its SQL facts without empty entries, "
                           "and its declared tests with their results on the built tables.",
            schema(models={"type": "array", "items": asset, "minItems": 1}), audit_brief,
            lambda models: {"kind": "brief"}, BRIEF_LIMIT))
    return Registry(found)


def built(manifest):
    """The models of a manifest, by name."""
    return {n["name"]: n for n in manifest["nodes"].values() if n["resource_type"] == "model"}


def documented(manifest):
    """Each model's dbt YAML docs, by name: the YAML file, description, meta, columns with their
    descriptions and tests, and model-level tests."""
    tests = defaultdict(list)
    for _, node in sorted(manifest["nodes"].items()):
        if node["resource_type"] == "test" and node.get("attached_node"):
            tests[node["attached_node"]].append(node)
    found = {}
    for name, node in built(manifest).items():
        columns = {c: {"description": column["description"], "tests": []} for c, column in node["columns"].items()}
        model_tests = []
        for test in tests[node["unique_id"]]:
            column = test.get("column_name")
            (columns[column]["tests"] if column else model_tests).append(declaration(test))
        patch = node["patch_path"]
        found[name] = {"yaml": patch and patch.split("://")[-1].replace("\\", "/"), "description": node["description"],
                       "meta": node["config"]["meta"], "columns": columns, "tests": model_tests}
    return found


def read_overrides(project):
    return yaml.safe_load((Path(project) / OVERRIDES).read_text(encoding="utf-8"))["assets"]


def stats(values):
    present = [v for v in values if v is not None]
    return {"nulls": len(values) - len(present), "distinct": len(set(present)),
            "min": min(present, default=None), "max": max(present, default=None)}


def declaration(test):
    """A test as dbt YAML declares it: its name, with its arguments when it has any."""
    meta = test["test_metadata"]
    args = {k: v for k, v in meta["kwargs"].items() if k not in ("column_name", "model")}
    return {meta["name"]: args} if args else meta["name"]


def dump(data):
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)
