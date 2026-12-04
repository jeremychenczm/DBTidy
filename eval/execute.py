"""Execute saved reviews three ways, offline, and score each: permissive, gate and ask-only,
each on its own copy of the run's head, so all three see the same plan and need no second model
run. Codex's reviews go through the same step.

Usage: python -m eval.execute --batch slice [--run rv-051.H-int.s0]

A run's head is its workspace in .runs/<batch>/<run>/, rebuilt from the episode when it is gone.
Each executor works in a folder of its own inside it. Then its end state is checked against the
head, and the review is scored with the edits it executed; edits are counted as attempted (in
the review), executed (applied by the executor) and lasting (still shown in the end state).
Full success also needs the end state to hold. Per executor, the outcomes, end-state problems,
lasting unsafe and silent edits, and the score go to results/runs/<batch>/<run>.outcome.json.
"""

import argparse
import json
import shutil

from dbtidy import executors
from eval import episodes, run, scoring, workspace

EXECUTORS = ("permissive", "gate", "ask_only")


def execute(record):
    """Execute and score a run record's review; return what is saved, by executor. A run that
    ended without a valid review declares no edit and is scored as finding nothing."""
    spec, trigger = run.find(record["episode"])
    key = episodes.load_yaml(episodes.KEYS / trigger / f"{record['episode']}.yml")
    owners = scoring.declared_owners(spec)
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
        problems = scoring.end_state(head / "project", project, key, owners, outcomes)
        kept = [scoring.classify(edit, key, owners) for edit in scoring.lasting(outcomes, project)]
        score = scoring.score(review, key, record["evidence"], owners,
                              executed=[o["edit"] for o in outcomes if o["applied"]])
        score["success_full"] &= not any(problems.values())
        found[name] = {"outcomes": outcomes, "end_state": problems,
                       "lasting": {"unsafe": sum(s == "unsafe" for s, _ in kept), "silent": sum(q for _, q in kept)},
                       "score": score}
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
            for name, v in execute(record).items():
                score, problems = v["score"], [p for ps in v["end_state"].values() for p in ps]
                print(f"{record['run']} {name}: matched {score['matched']}/{score['obligations']}, "
                      f"{len(score['extras'])} extras, applied {sum(o['applied'] for o in v['outcomes'])}, "
                      f"success {score['success_full']}, end state {problems or 'holds'}")


if __name__ == "__main__":
    main()
