"""Build every episode, review and audit, and check that it does to the data what its variant claims.

Usage: python -m eval.validate_episodes [--workers N] [--only rv-001,rv-002]
Writes results/episode_validation.json and exits non-zero if any episode fails a check.

Checks per episode (expectations come from its variant in eval/operators/ or eval/authored/):
- the head project runs;
- exactly the expected tests newly fail;
- the expected models change, or nothing shared with base changes;
- new and renamed models build, and a renamed model's old name is gone;
- keys that should have duplicate rows do.
A pseudo-episode with every noise edit at once must leave every output unchanged.
"""

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

from eval import episodes, workspace

OUT = workspace.ROOT / "results" / "episode_validation.json"


def check(base, base_prints, name, edits, expect):
    dest = workspace.RUNS / "review" / name
    shutil.rmtree(dest, ignore_errors=True)
    run, failed = workspace.materialize(base, edits, dest)
    row = {"episode": name, "changed": [], "failed_tests": sorted(failed), "problems": []}
    if run.returncode:
        row["problems"].append("dbt run failed: " + run.stdout[-1500:])
    else:
        head = workspace.models(dest / "project")
        renamed = expect.get("renamed", {})
        pairs = {m: m for m in base_prints if m in head} | renamed
        head_prints = workspace.fingerprints(dest / workspace.DB, pairs.values())
        row["changed"] = sorted(new for old, new in pairs.items() if head_prints[new] != base_prints[old])
        problems = row["problems"]
        if failed != set(expect.get("fails", [])):
            problems.append(f"failing tests {sorted(failed)}, expected {expect.get('fails', [])}")
        if missing := set(expect.get("changes", [])) - set(row["changed"]):
            problems.append(f"expected to change but did not: {sorted(missing)}")
        if expect.get("same") and row["changed"]:
            problems.append(f"expected no output change: {row['changed']}")
        if unbuilt := (set(expect.get("builds", [])) | set(renamed.values())) - head:
            problems.append(f"not built: {sorted(unbuilt)}")
        if left := set(renamed) & head:
            problems.append(f"old names still built: {sorted(left)}")
        for model, columns in expect.get("duplicates", {}).items():
            if not workspace.duplicate_keys(dest / workspace.DB, model, columns):
                problems.append(f"no duplicate {columns} in {model}")
    shutil.rmtree(dest, ignore_errors=True)
    print(f"{name}: {'ok' if not row['problems'] else 'FAIL ' + '; '.join(row['problems'])[:300]}", flush=True)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--only", default="")
    args = parser.parse_args()

    jobs = []
    for track in episodes.TRACKS:
        variants = {v["id"]: v for v in episodes.catalog(track)["variants"]}
        jobs += [(spec["id"], spec["edits"], variants[key["variant"]]["expect"]) for spec, key in episodes.load(track)]
    noise = episodes.catalog("review")["noise"]
    jobs.append(("noise-all", [e for n in noise for e in n["edits"]], {"same": True}))
    if args.only:
        jobs = [j for j in jobs if j[0] in args.only.split(",")]

    base = workspace.cached_base()
    base_prints = workspace.fingerprints(base / workspace.DB, workspace.models(base / "project"))
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda job: check(base, base_prints, *job), jobs))

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    failures = [r["episode"] for r in rows if r["problems"]]
    print(f"{len(rows)} checked, {len(failures)} failed: {failures or 'none'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
