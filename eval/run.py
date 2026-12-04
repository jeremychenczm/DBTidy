"""Run one dbtidy condition on one episode and save its run record.

Usage: python -m eval.run --batch slice --condition H-int --episode rv-051 [--sample 0]
                          [--batch-cap 1] [--run-cap 0.25]

The run works in .runs/<batch>/<run>/, the episode's head built from the cached base. Its record
goes to results/runs/<batch>/<run>.json, its model calls to the batch's ledger in the same folder,
and the replies to the response cache in results/cache/. A record holds the run's status, counts,
context sizes, review, observed evidence and full transcript, all with absolute paths redacted,
and the ledger rows of its model calls, so its tokens, cost and time can be read from it alone.
"""

import argparse
import dataclasses
import json
import shutil

from dbtidy import harness, interface, llm, prompt, raw
from dbtidy.ledger import Ledger
from eval import episodes, workspace

RESULTS = workspace.ROOT / "results" / "runs"
CACHE = workspace.ROOT / "results" / "cache"
CONDITIONS = {  # condition -> tools, model, reasoning effort
    "H-raw": ("raw", "gpt-6-luna", "low"),
    "H-int": ("interface", "gpt-6-luna", "low"),
    "H-raw-F": ("raw", "gpt-6.1-sol", "medium"),
    "H-int-F": ("interface", "gpt-6.1-sol", "medium"),
}


def find(episode):
    track = next(t for t, prefix in episodes.TRACKS.items() if episode.startswith(prefix))
    return episodes.load_yaml(episodes.EPISODES / track / f"{episode}.yml"), track


def run(condition, episode, batch, sample=0, batch_cap=1.0, run_cap=0.25, client=None):
    """Run the condition and return its record. client stands in for the OpenAI client in tests."""
    spec, trigger = find(episode)
    tools, name, effort = CONDITIONS[condition]
    run_id = f"{episode}.{condition}.s{sample}"
    base, dest = workspace.cached_base(), workspace.RUNS / batch / run_id
    shutil.rmtree(dest, ignore_errors=True)
    workspace.materialize(base, spec["edits"], dest)
    project, db = dest / "project", dest / workspace.DB
    review = trigger == "review"
    if tools == "raw":
        diff = (episodes.EPISODES / trigger / spec["pr"]).read_text(encoding="utf-8") if review else None
        registry = raw.tools(project, db, diff=diff)
    else:
        registry = interface.tools(project, db, base=base / "project" if review else None)

    out = RESULTS / batch
    out.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(out / "ledger.jsonl", batch_cap, run_cap)
    model = llm.Model(name, effort, ledger, CACHE, run_id, condition, sample, client)
    found = harness.run(model, prompt.system(trigger, registry), prompt.task(trigger, spec.get("scope")),
                        registry, dest)
    record = {"run": run_id, "batch": batch, "condition": condition, "episode": episode, "sample": sample,
              "model": name, "effort": effort, **dataclasses.asdict(found), "calls": model.rows}
    (out / f"{run_id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", required=True)
    parser.add_argument("--condition", required=True, choices=CONDITIONS)
    parser.add_argument("--episode", required=True)
    parser.add_argument("--sample", type=int, default=0)
    parser.add_argument("--batch-cap", type=float, default=1.0)
    parser.add_argument("--run-cap", type=float, default=0.25)
    args = parser.parse_args()
    record = run(args.condition, args.episode, args.batch, args.sample, args.batch_cap, args.run_cap)
    cost = sum(row["cost"] for row in record["calls"])
    print(f"{record['run']}: {record['status']} after {record['turns']} turns, "
          f"{len((record['review'] or {}).get('findings', []))} findings, ${cost:.4f} at list price")


if __name__ == "__main__":
    main()
