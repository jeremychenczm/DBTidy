"""B-shelf: what off-the-shelf dbt tooling finds, scored like an agent.

Usage: python -m eval.baselines.shelf.run [--workers N] [--only id,id]
Writes results/baselines/shelf.json and prints recall and success by track, split and family.
With --rescore, saved alarms are scored again against the current keys, without running any tool.

Per episode, on the built head project:
- dbt tests (Slim CI style): every test that fails on a model in scope;
- dbt-project-evaluator: undocumented models and models without a primary-key test;
- dbt-checkpoint: models without a description or without an `owner` meta key.
Scope is `state:modified+` against the base build for a review, and the audit list for an
audit. Each alarm becomes a `flag` finding; the tools never edit anything. Their findings cite
the tool output as evidence covering both the docs and the code, since these tools read both.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import yaml

from eval import episodes, scoring, workspace

HERE = Path(__file__).parent
ANSI = re.compile(r"\x1b\[[0-9;]*m")
OUT = workspace.ROOT / "results" / "baselines" / "shelf.json"
PACKAGES = workspace.RUNS / "shelf" / "dbt_packages"
EVALUATOR = {"fct_undocumented_models": "missing_metadata", "fct_missing_primary_key_tests": "grain_drift"}
CHECKPOINT = {"check-model-has-description": [], "check-model-has-meta-keys": ["--meta-keys", "owner", "--allow-extra-keys"]}


def install_evaluator():
    """Run `dbt deps` once into a cached dbt_packages folder."""
    if PACKAGES.exists():
        return
    tmp = workspace.RUNS / "shelf" / "deps"
    shutil.rmtree(tmp, ignore_errors=True)
    workspace.copy_fixture(tmp)
    shutil.copy(HERE / "packages.yml", tmp)
    result = subprocess.run(["dbt", "deps", "--project-dir", str(tmp.resolve()), "--profiles-dir", str(tmp.resolve())],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(result.stdout[-2000:] + result.stderr[-2000:])
    shutil.move(tmp / "dbt_packages", PACKAGES)
    shutil.move(tmp / "package-lock.yml", PACKAGES / "package-lock.yml")
    shutil.rmtree(tmp)


def in_scope(spec, project, db):
    if spec["track"] == "audit":
        return set(spec["scope"])
    base_target = workspace.RUNS / "base" / "project" / "target"
    result = workspace.dbt(["ls", "--select", "state:modified+", "--state", str(base_target), "--resource-type",
                            "model", "--output", "name", "--quiet"], project, db)
    return set(result.stdout.split())


def alarms(spec, dest):
    """(model, issue) pairs raised by the three tools on the episode's head project."""
    project, db = dest / "project", dest / workspace.DB
    nodes = workspace.manifest(project)["nodes"].values()
    by_id = {n["unique_id"]: n["name"] for n in nodes}
    tests = {n["name"]: by_id.get(n.get("attached_node")) for n in nodes if n["resource_type"] == "test"}
    found = {(tests[t], "broken_claim") for t in workspace.failed_tests(project) if tests.get(t)}
    scope = in_scope(spec, project, db)

    shutil.copy(HERE / "packages.yml", project)
    shutil.copytree(PACKAGES, project / "dbt_packages", ignore=shutil.ignore_patterns("package-lock.yml"))
    shutil.copy(PACKAGES / "package-lock.yml", project)
    evaluator_vars = json.dumps(yaml.safe_load((HERE / "evaluator_vars.yml").read_text(encoding="utf-8")))
    result = workspace.dbt(["build", "--select", "package:dbt_project_evaluator", "--vars", evaluator_vars], project, db)
    if "Done." not in result.stdout:
        raise RuntimeError(f"{spec['id']}: evaluator did not run: {result.stdout[-2000:]}")
    with duckdb.connect(str(db), read_only=True) as con:
        for table, issue in EVALUATOR.items():
            found |= {(name, issue) for (name,) in con.execute(f"select resource_name from {table}").fetchall()}

    paths = {n["original_file_path"].replace("\\", "/"): n["name"] for n in workspace.manifest(project)["nodes"].values()
             if n["resource_type"] == "model" and n["package_name"] == "parcels"}
    config = str((HERE / "dbt-checkpoint.yaml").resolve())
    for hook, extra in CHECKPOINT.items():
        result = subprocess.run([shutil.which(hook), "--manifest", "target/manifest.json", "--config", config, *extra,
                                 *sorted(paths)], cwd=project, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", env={**os.environ, "NO_COLOR": "1"})
        for line in result.stdout.splitlines():
            path = ANSI.sub("", line).split(":")[0].strip().replace("\\", "/")
            if path in paths:
                found.add((paths[path], "missing_metadata"))
    return sorted((model, issue) for model, issue in found if model in scope)


def edits_hash(spec):
    return hashlib.sha256(json.dumps(spec["edits"], sort_keys=True).encode()).hexdigest()[:16]


def score_alarms(spec, key, found):
    log = {f"shelf:{i}": {"kind": "brief", "asset": model} for i, (model, _) in enumerate(found)}
    review = {"findings": [{"asset": model, "issue": issue, "claim": f"{issue} reported by off-the-shelf tooling",
                            "evidence": [f"shelf:{i}"], "action": {"kind": "flag"}}
                           for i, (model, issue) in enumerate(found)]}
    return scoring.score(review, key, log, scoring.declared_owners(spec))


def run(spec, key):
    dest = workspace.RUNS / "shelf" / spec["id"]
    shutil.rmtree(dest, ignore_errors=True)
    workspace.materialize(workspace.RUNS / "base", spec["edits"], dest.resolve())
    found = alarms(spec, dest.resolve())
    shutil.rmtree(dest, ignore_errors=True)
    result = score_alarms(spec, key, found)
    print(f"{spec['id']}: findings={found} matched={result['matched']}/{result['obligations']}", flush=True)
    return {"episode": spec["id"], "edits": edits_hash(spec), "findings": found, "score": result}


def rescore(pairs):
    """Score saved alarms against the current keys, without rerunning any tool. Only valid while
    each episode's edits are unchanged, which the saved hash checks."""
    by_id = {spec["id"]: (spec, key) for spec, key in pairs}
    rows = json.loads(OUT.read_text(encoding="utf-8"))
    for row in rows:
        spec, key = by_id[row["episode"]]
        if row["edits"] != edits_hash(spec):
            raise SystemExit(f"{row['episode']} changed since its tools ran; rerun without --rescore")
        row["score"] = score_alarms(spec, key, [tuple(f) for f in row["findings"]])
    return rows


def report(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        k = keys[row["episode"]]
        groups[(k["track"], k["split"])].append((k, row["score"]))
        groups[(k["track"], k["split"], k["family"])].append((k, row["score"]))
    for name, pairs in sorted(groups.items()):
        s = scoring.summarize(pairs)
        print(f"{' / '.join(name):28} n={s['episodes']:3} recall={s['recall']} success={s['success_full']} "
              f"false_alarm={s['false_alarm_rate']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--only", default="")
    parser.add_argument("--rescore", action="store_true", help="score saved alarms against the current keys")
    args = parser.parse_args()
    pairs = [pair for track in episodes.TRACKS for pair in episodes.load(track)]
    if args.only:
        pairs = [p for p in pairs if p[0]["id"] in args.only.split(",")]
    if args.rescore:
        rows = rescore(pairs)
    else:
        workspace.cached_base()
        install_evaluator()
        with ThreadPoolExecutor(args.workers) as pool:
            rows = list(pool.map(lambda pair: run(*pair), pairs))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    report(rows, {spec["id"]: key for spec, key in pairs})
    sys.exit(0)


if __name__ == "__main__":
    main()
