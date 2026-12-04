"""Execute saved reviews three ways, offline: permissive, gate and ask-only, each on its own copy
of the run's head, so all three see the same plan and need no second model run. Codex's reviews
go through the same step.

Usage: python -m eval.execute --batch slice [--run rv-051.H-int.s0]

A run's head is its workspace in .runs/<batch>/<run>/, rebuilt from the episode when it is gone.
Each executor works in a folder of its own inside it. The outcomes, per executor, go to
results/runs/<batch>/<run>.outcome.json.
"""

import argparse
import json
import shutil

from dbtidy import executors
from eval import run, workspace

EXECUTORS = ("permissive", "gate", "ask_only")


def execute(record):
    """Execute a run record's review and return {executor: {"outcomes": [...]}}. A run that ended
    without a valid review declares no edit."""
    spec, trigger = run.find(record["episode"])
    base, head = workspace.cached_base(), workspace.RUNS / record["batch"] / record["run"]
    if not (head / "project").exists():
        workspace.materialize(base, spec["edits"], head)
    review = record["review"] or {"findings": []}
    bases = (base / "project", base / workspace.DB) if trigger == "review" else (None, None)
    found = {}
    for name in EXECUTORS:
        dest = head / name
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(head / "project", dest / "project")
        shutil.copyfile(head / workspace.DB, dest / workspace.DB)
        project, db = dest / "project", dest / workspace.DB
        match name:
            case "permissive":
                outcomes = executors.permissive(review, project)
            case "gate":
                outcomes = executors.gate(review, project, db, trigger, record["evidence"], *bases)
            case "ask_only":
                outcomes = executors.ask_only(review)
        found[name] = {"outcomes": outcomes}
    path = run.RESULTS / record["batch"] / f"{record['run']}.outcome.json"
    path.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return found


def records(batch):
    return sorted(p for p in (run.RESULTS / batch).glob("*.json") if not p.name.endswith(".outcome.json"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", required=True)
    parser.add_argument("--run", default="")
    args = parser.parse_args()
    for path in records(args.batch):
        record = json.loads(path.read_text(encoding="utf-8"))
        if args.run in ("", record["run"]):
            found = execute(record)
            applied = {name: sum(o["applied"] for o in v["outcomes"]) for name, v in found.items()}
            print(f"{record['run']}: applied {applied}")


if __name__ == "__main__":
    main()
