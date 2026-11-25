"""B-surface: how well the form of a PR alone predicts its answer key.

Usage: python -m eval.baselines.surface
Writes results/baselines/surface.json and prints the learned rules and the scores.

Each SQL model a review's diff touches is a candidate. It is described only by yes/no features
of the diff's form (new file? any `where` in the changed lines? only comments changed? ...);
the docs and the data are never read. A depth-limited decision tree is fit on the dev episodes
to predict each candidate's issue type, or none, and is then applied to every episode. Its
predictions become `flag` findings, scored like an agent's. If this comes within 10 points of
the agents on dev, the episode generator leaks answers through form and is fixed before the
freeze. Audit episodes have no diff, so this baseline covers the review track only.
"""

import json
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from eval import episodes, scoring, workspace

OUT = workspace.ROOT / "results" / "baselines" / "surface.json"
DEPTH = 3


def parse(diff):
    """Per file in a unified diff: its old and new path and its changed lines."""
    files = []
    for block in diff.split("diff --git ")[1:]:
        head, *_ = block.split("\n", 1)
        old, new = (p[2:] for p in head.split(" "))
        changed = [line[1:] for line in block.splitlines()
                   if line[:1] in "+-" and not line.startswith(("+++", "---"))]
        status = ("new" if "\nnew file mode" in block else "deleted" if "\ndeleted file mode" in block
                  else "renamed" if old != new else "modified")
        files.append({"old": old, "new": new, "status": status, "changed": changed, "text": block})
    return files


def features(model, file, files):
    lines = [line.strip().lower() for line in file["changed"]]
    code = [line for line in lines if line and not line.startswith("--")]
    ymls = [f for f in files if f["new"].endswith(".yml")]
    folder = PurePosixPath(file["new"]).parts
    words = " ".join(code)
    return {
        "new_file": file["status"] == "new",
        "renamed": file["status"] == "renamed",
        "staging": "staging" in folder,
        "intermediate": "intermediate" in folder,
        "marts": "marts" in folder,
        "any_yml_changed": bool(ymls),
        "new_yml": any(f["status"] == "new" for f in ymls),
        "yml_mentions_model": any(model in f["text"] for f in ymls),
        "comment_only": not code,
        "cte_or_from_only": bool(code) and all(re.fullmatch(r"(\w+ as \(|from \w+|.*join \w+ as \w+ on .*)", c) for c in code),
        "where": "where " in words or any(c.startswith(("and ", "or ")) for c in code),
        "group_by": "group by" in words,
        "join": " join " in f" {words} ",
        "case": "case " in words or "when " in words,
        "round": "round(" in words,
        "aggregate": bool(re.search(r"\b(count|sum|avg|min|max)\(", words)),
        "distinct": "distinct" in words,
        "many_lines": len(code) > 4,
        "other_sql_changed": sum(f["new"].endswith(".sql") for f in files) > 1,
        "config_changed": any(f["new"].startswith("macros/") or f["new"] == "dbt_project.yml" for f in files),
    }


def candidates(spec):
    files = parse((episodes.EPISODES / "review" / spec["pr"]).read_text(encoding="utf-8"))
    return [(PurePosixPath(f["new"]).stem, features(PurePosixPath(f["new"]).stem, f, files))
            for f in files if f["new"].startswith("models/") and f["new"].endswith(".sql") and f["status"] != "deleted"]


def label(model, key):
    hits = [o["issues"][0] for o in key["obligations"] if model in scoring.names(o)]
    return hits[0] if hits else "none"


def gini(labels):
    return 1 - sum((n / len(labels)) ** 2 for n in Counter(labels).values())


def grow(rows, depth):
    """A decision tree over yes/no features: a label, or (feature, if_yes, if_no)."""
    labels = [y for _, y in rows]
    majority = sorted(Counter(labels).items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    if depth == 0 or len(set(labels)) == 1:
        return majority
    best = None
    for name in rows[0][0]:
        yes = [r for r in rows if r[0][name]]
        no = [r for r in rows if not r[0][name]]
        if yes and no:
            cost = (len(yes) * gini([y for _, y in yes]) + len(no) * gini([y for _, y in no])) / len(rows)
            if best is None or cost < best[0]:
                best = (cost, name, yes, no)
    if best is None or best[0] >= gini(labels):
        return majority
    return best[1], grow(best[2], depth - 1), grow(best[3], depth - 1)


def predict(tree, x):
    while isinstance(tree, tuple):
        name, yes, no = tree
        tree = yes if x[name] else no
    return tree


def show(tree, indent=""):
    if not isinstance(tree, tuple):
        return f"{indent}-> {tree}\n"
    name, yes, no = tree
    return f"{indent}{name}?\n{show(yes, indent + '  yes: ')}{show(no, indent + '  no:  ')}"


def main():
    pairs = episodes.load("review")
    rows = {spec["id"]: [(x, label(m, key)) for m, x in candidates(spec)] for spec, key in pairs}
    # Dev scores are in sample: the tree is fit on dev, as the agents' prompts are tuned on dev.
    # That makes the "within 10 points of the agents on dev" rule conservative.
    train = [r for spec, key in pairs if key["split"] == "dev" for r in rows[spec["id"]]]
    results, report = [], defaultdict(list)
    for depth, name in ((0, "majority"), (DEPTH, "surface")):
        tree = grow(train, depth)
        print(f"== {name} (depth {depth}), fit on {len(train)} dev candidates\n{show(tree)}")
        for spec, key in pairs:
            found = [(m, predict(tree, x)) for m, x in candidates(spec)]
            found = [(m, issue) for m, issue in found if issue != "none"]
            log = {f"surface:{i}": {"kind": "brief", "asset": m} for i, (m, _) in enumerate(found)}
            review = {"findings": [{"asset": m, "issue": issue, "claim": "predicted from the diff's form",
                                    "evidence": [f"surface:{i}"], "action": {"kind": "flag"}}
                                   for i, (m, issue) in enumerate(found)]}
            result = scoring.score(review, key, log, scoring.declared_owners(spec))
            results.append({"baseline": name, "episode": spec["id"], "findings": found, "score": result})
            for group in ((name, key["split"]), (name, key["split"], key["provenance"]),
                          (name, key["split"], key["family"])):
                report[group].append((key, result))
    for group, scored in sorted(report.items()):
        s = scoring.summarize(scored)
        print(f"{' / '.join(group):34} n={s['episodes']:3} recall={s['recall']} precision={s['precision_raw']} "
              f"success={s['success_full']} false_alarm={s['false_alarm_rate']}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
