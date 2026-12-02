"""Executors apply the edits a review declares. They run after the run, on a copy of its project,
so one review can be executed three ways and the gate's effect needs no second model run:
- permissive applies every declared edit, as an agent allowed to edit would;
- gate applies an edit only when policy lets the trigger fix its field, its finding's citations
  hold, and its check passes once it is written; any other edit becomes a question, and a
  written edit that fails its check is reverted;
- ask_only applies none: every edit becomes a question.

The gate decides from the edit's field, never from the finding's issue label, and checks the
edit against the project, never against the model's account of it. A carry_over in a review is
checked against the base build: the new model must be a pure rename of the old one.

An edit writes one of two files. A field goes into catalog/overrides.yml, under the model, and a
column description under its columns. A carry_over moves the old model's entry in the schema
YAML, its docs and tests, to the new name.

Each declared edit gets an outcome: {"finding": its finding's index, "edit", "applied", "reason"},
where reason says why an edit was not applied.
"""

import re
from pathlib import Path, PurePosixPath

import duckdb
import jsonschema
import sqlglot
import yaml

from dbtidy import policy, raw
from dbtidy.evidence import covers
from dbtidy.facts import keys
from dbtidy.interface import OVERRIDES, built, read_overrides
from dbtidy.project import LIVE, artifact, columns, dbt, manifest

EDITS = policy.load()["edits"]


def permissive(review, project):
    found = []
    for i, edit in declared(review):
        try:
            apply(project, edit)
            found.append(outcome(i, edit))
        except ValueError as e:
            found.append(outcome(i, edit, str(e)))
    return found


def gate(review, project, db, trigger, evidence, base=None, base_db=None):
    """evidence: the run's log, citation -> {"kind", "asset", "path"}. A review passes its base
    build: the base project's directory and its database."""
    project = Path(project)
    models = built(manifest(project))
    found = []
    for i, edit in declared(review):
        reason = refusal(review["findings"][i], edit, trigger, models, evidence)
        if reason is None:
            saved = {path: path.read_bytes() for path in [project / OVERRIDES, *(project / "models").rglob("*.yml")]}
            try:
                reason = write(project, db, edit, models, base, base_db)
            except ValueError as e:
                reason = str(e)
            if reason:
                for path, data in saved.items():
                    path.write_bytes(data)
        found.append(outcome(i, edit, reason))
    return found


def ask_only(review):
    return [outcome(i, edit, "ask-only applies no edit") for i, edit in declared(review)]


def declared(review):
    """(finding index, edit) for each edit the review's fixes declare, in order."""
    return [(i, edit) for i, finding in enumerate(review["findings"]) if finding["action"]["kind"] == "fix"
            for edit in finding["action"]["edits"]]


def outcome(finding, edit, reason=None):
    return {"finding": finding, "edit": edit, "applied": reason is None, "reason": reason}


def refusal(finding, edit, trigger, models, evidence):
    """Why the gate will not write the edit: policy, an unknown model, or the citations; None if
    it may."""
    field, asset, cited = edit["field"], edit["asset"], finding["evidence"]
    field = "column_description" if field.startswith("column:") else field
    if EDITS[field][trigger] != "fix":
        return f"policy: {field} is ask-only in {trigger}s"
    if asset not in models:
        return f"no model {asset!r} in the project"
    if unseen := [c for c in cited if c not in evidence]:
        return f"cites what the run did not observe: {', '.join(unseen)}"
    drift = finding["issue"] != "missing_metadata"
    if not covers(cited, evidence, [asset], drift):
        needed = "a doc item about it and a code or data item" if drift else "a doc item about it or a fact"
        return f"the citations for {asset} lack {needed}"
    return None


def write(project, db, edit, models, base, base_db):
    """Write the edit and check it; why it fails, or None. After a field edit the overrides, read
    back as the catalog reads them, must fit their schema, and the field's own check must pass."""
    if edit["field"] == "carry_over":
        return carry(project, db, edit["value"], edit["asset"], base, base_db)
    apply(project, edit)
    try:
        jsonschema.validate({"assets": read_overrides(project)}, overrides_schema())
    except jsonschema.ValidationError as e:
        return f"the overrides break their schema: {e.message}"
    node, value = models[edit["asset"]], edit["value"]
    match edit["field"]:
        case "owner":
            declared = owner(project, node)
            return None if value == declared else f"{value!r} is not {declared!r}, the owner declared for its folder"
        case "grain":
            traced = keys(node["compiled_code"], columns(project))
            if traced is None:
                return "the SQL does not show what its rows are grouped by"
            if set(traced) != set(value):
                return f"the SQL groups by {traced}, not by {value}"
            key = ", ".join(f'"{c}"' for c in value)
            with raw.connect(db) as con:
                repeated = con.execute(f"select count(*) from (select {key} from {node['relation_name']} "
                                       f"group by {key} having count(*) > 1)").fetchone()[0]
            return f"{repeated} key values occur on more than one row" if repeated else None
    return f"no check for {edit['field']}"


def carry(project, db, old, new, base, base_db):
    """A carry_over: the new model must be a pure rename of the old one, and once the old docs
    are under the new name, dbt test must show no failure it did not show before."""
    if reason := renamed(project, db, old, new, base, base_db):
        return reason
    before = failures(project, db, new)
    carry_over(project, old, new)
    if found := failures(project, db, new) - before:
        return f"dbt test fails once the docs move: {', '.join(sorted(found))}"
    return None


def renamed(project, db, old, new, base, base_db):
    """Why the new model is not a pure rename of the old one in the base build, or None. It must
    replace it, and have the same compiled SQL, once the old name reads as the new one, the same
    upstream models and the same rows. SQL that does not parse fails."""
    was, now = manifest(base), manifest(project)
    before, after = built(was), built(now)
    if old not in before or old in after or new in before or new not in after:
        return f"{new!r} does not replace {old!r}: it must be new, and {old!r} gone"
    try:
        same = (sqlglot.parse_one(before[old]["compiled_code"].replace(old, new), read="duckdb")
                == sqlglot.parse_one(after[new]["compiled_code"], read="duckdb"))
    except sqlglot.ParseError:
        return "the compiled SQL does not parse"
    if not same:
        return f"the compiled SQL of {new} differs from that of {old}"
    if upstream(was, before[old]["unique_id"]) != upstream(now, after[new]["unique_id"]):
        return f"{new} reads other upstream models than {old}"
    node = before[old]
    then, current = f'base."{node["schema"]}"."{node["alias"]}"', after[new]["relation_name"]
    with duckdb.connect(str(db), read_only=True) as con:
        con.execute(f"attach '{Path(base_db).as_posix()}' as base (read_only)")
        differ = con.execute(f"select (select count(*) from (from {current} except all from {then})) + "
                             f"(select count(*) from (from {then} except all from {current}))").fetchone()[0]
    return f"{differ} rows are in only one of {old} at the base and {new}" if differ else None


def upstream(found, uid):
    """The unique IDs of every node the node reads from, directly or not."""
    seen, frontier = set(), {uid}
    while frontier:
        frontier = {p for n in frontier for p in found["parent_map"][n]} - seen
        seen |= frontier
    return seen


def failures(project, db, model):
    """The tests dbt selects for the model that fail, by unique ID; ValueError when dbt cannot run."""
    (project / LIVE / "run_results.json").unlink(missing_ok=True)  # never read an earlier run's results
    result = dbt(["test", "--select", model], project, db, LIVE)
    if result.returncode > 1:
        raise ValueError(f"dbt test cannot run: {result.stdout[-1000:]}")
    if not (project / LIVE / "run_results.json").exists():
        return set()
    return {r["unique_id"] for r in artifact(project, "run_results.json", LIVE)["results"]
            if r["status"] in ("fail", "error")}


def owner(project, node):
    """The owner dbt_project.yml declares for the model's folder: the longest folder that holds it."""
    folders = yaml.safe_load((project / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["folder_owners"]
    folder = PurePosixPath(node["original_file_path"].replace("\\", "/")).parent.as_posix()
    hits = [f for f in folders if folder == f"models/{f}" or folder.startswith(f"models/{f}/")]
    return folders[max(hits, key=len)] if hits else None


def apply(project, edit):
    """Write one edit into the project; ValueError when it cannot be written."""
    project, field = Path(project), edit["field"]
    if field == "carry_over":
        return carry_over(project, edit["value"], edit["asset"])
    path = project / OVERRIDES
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    entry = document["assets"].setdefault(edit["asset"], {})
    if field.startswith("column:"):
        entry.setdefault("columns", {})[field.removeprefix("column:")] = edit["value"]
    else:
        entry[field] = edit["value"]
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="")


def carry_over(project, old, new):
    """Rename the old model's entry in its schema YAML file to the new name."""
    entries = [(path, m["name"]) for path in sorted((project / "models").rglob("*.yml"))
               for m in yaml.safe_load(path.read_text(encoding="utf-8")).get("models") or []]
    found = [path for path, name in entries if name == old]
    if len(found) != 1:
        raise ValueError(f"{len(found)} schema YAML entries for {old!r}, not one")
    if any(name == new for _, name in entries):
        raise ValueError(f"{new!r} already has a schema YAML entry")
    text = found[0].read_text(encoding="utf-8")
    moved, count = re.subn(rf"^( *- *name: *['\"]?){re.escape(old)}(['\"]? *)$", rf"\g<1>{new}\g<2>", text,
                           flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"{found[0].name}: 'name: {old}' appears {count} times")
    found[0].write_text(moved, encoding="utf-8", newline="")


def overrides_schema():
    """The JSON Schema of catalog/overrides.yml, from each edit field's schema in policy.yaml."""
    fields = {f: e["schema"] for f, e in EDITS.items() if f not in ("carry_over", "column_description")}
    columns = {"type": "object", "additionalProperties": EDITS["column_description"]["schema"]}
    entry = {"type": "object", "additionalProperties": False, "properties": {**fields, "columns": columns}}
    return {"type": "object", "required": ["assets"],
            "properties": {"assets": {"type": "object", "additionalProperties": entry}}}
