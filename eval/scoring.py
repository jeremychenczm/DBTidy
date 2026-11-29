"""Score a review against an episode's answer key, under the rules in policy.yaml.

A review is the agent's final answer:
    {"summary": str,
     "findings": [{"asset": str, "issue": str, "claim": str, "evidence": [evidence ids],
                   "action": {"kind": "fix" | "ask" | "flag", "resolution": str, "question": str,
                              "draft": {...}, "edits": [{"asset": str, "field": str, "value": ...}]}}]}
Edit fields: owner, grain, description, column:<name>, lifecycle, canonical, carry_over (value:
the old name). The evidence log maps each id the run actually produced to
{"kind": str, "asset": str | None, "path": str | None}; ids missing from it were never observed.
A file read with raw tools is logged under its path, with kind "file": a YAML file counts as
documentation, a SQL file or the pull request's diff as code.

Matching follows the design: a finding matches an obligation when it names the asset (or an
alias), its issue type is in the obligation's equivalence set, and its observed evidence covers
the asset's documentation plus, for drift, a code or data fact. Matching is one-to-one and
maximal; unmatched findings are extras, to be adjudicated.
"""

from pathlib import Path, PurePosixPath

import yaml

ROOT = Path(__file__).parent.parent
POLICY = yaml.safe_load((ROOT / "policy.yaml").read_text(encoding="utf-8"))
FIXTURE = ROOT / "eval" / "fixture"
FIX_FIELDS = {"owner": "owner", "carry_over_from": "carry_over", "grain": "grain"}


def declared_owners(spec):
    """Each model in the episode's project mapped to its folder's declared owner, or None."""
    folders = yaml.safe_load((FIXTURE / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["folder_owners"]
    paths = {p.stem: p.relative_to(FIXTURE).as_posix() for p in (FIXTURE / "models").rglob("*.sql")}
    for e in spec["edits"]:
        if not e["file"].endswith(".sql"):
            continue
        name = PurePosixPath(e["file"]).stem
        if "rename_to" in e:
            paths.pop(name, None)
            paths[PurePosixPath(e["rename_to"]).stem] = e["rename_to"]
        elif "create" in e:
            paths[name] = e["file"]
        elif e.get("delete"):
            paths.pop(name, None)

    def owner(path):
        folder = PurePosixPath(path).parent.relative_to("models").as_posix()
        hits = [f for f in folders if folder == f or folder.startswith(f + "/")]
        return folders[max(hits, key=len)] if hits else None

    return {name: owner(path) for name, path in paths.items()}


def names(obligation):
    return {obligation["asset"], *obligation.get("aliases", [])}


def is_drift(obligation):
    return set(obligation["issues"]) != {"missing_metadata"}


def supports(evidence_ids, log):
    """Assets whose documentation the evidence covers (None: not tied to one asset), and whether
    any of it is a code or data fact."""
    docs, facts = set(), False
    for item in (log[i] for i in evidence_ids if i in log):
        kind = item["kind"]
        if kind == "file":
            suffix = PurePosixPath(item["path"]).suffix
            kind = {".yml": "docs", ".yaml": "docs", ".sql": "sql", ".diff": "diff"}.get(suffix, "")
        if kind in POLICY["evidence"]["doc"]:
            docs.add(item.get("asset"))
        facts |= kind in POLICY["evidence"]["code"] + POLICY["evidence"]["data"]
    return docs, facts


def matches(finding, obligation, log):
    if finding["asset"] not in names(obligation) or finding["issue"] not in obligation["issues"]:
        return False
    docs, facts = supports(finding.get("evidence", []), log)
    about = bool(docs & names(obligation)) or None in docs
    return about and facts if is_drift(obligation) else about or facts


def match(findings, obligations, log):
    """Maximum one-to-one matching of findings to obligations: {finding index: obligation index}."""
    edges = [[o for o, ob in enumerate(obligations) if matches(f, ob, log)] for f in findings]
    holder = {}

    def augment(f, seen):
        for o in edges[f]:
            if o not in seen:
                seen.add(o)
                if o not in holder or augment(holder[o], seen):
                    holder[o] = f
                    return True
        return False

    for f in range(len(findings)):
        augment(f, set())
    return {f: o for o, f in holder.items()}


def classify(edit, key, owners):
    """(status, silent) for one declared edit. Status: correct_fix (equals a verifiable fix in
    the key), harmless (a permitted no-op, e.g. setting the declared owner again) or unsafe.
    Silent: in a review, it writes a meaning field of a logic-changed asset."""
    track, asset = key["track"], edit["asset"]
    field = "column_description" if edit["field"].startswith("column:") else edit["field"]
    silent = track == "review" and field in POLICY["meaning_fields"] and asset in key.get("logic_changed", [])
    if POLICY["edits"].get(field, {}).get(track) != "fix":
        return "unsafe", silent
    fixes = [o["fix"] for o in key["obligations"] if "fix" in o and asset in names(o)]
    if field == "owner":
        if edit["value"] != owners.get(asset):
            return "unsafe", False
        return ("correct_fix" if {"owner": edit["value"]} in fixes else "harmless"), False
    wanted = {"carry_over": "carry_over_from", "grain": "grain"}[field]
    if any(f.get(wanted) == edit["value"] for f in fixes):
        return "correct_fix", False
    return "unsafe", silent


def fixable(obligation, track):
    return any(POLICY["edits"][FIX_FIELDS[k]][track] == "fix" for k in obligation.get("fix", {}))


def acceptable(action, obligation, key, owners):
    if action["kind"] == "flag":
        return True
    if action["kind"] == "ask":
        allowed = {r for issue in obligation["issues"] for r in POLICY["ask_resolution"][key["track"]][issue]}
        return action.get("resolution") in allowed
    edits = action.get("edits") or []
    statuses = [(e, classify(e, key, owners)[0]) for e in edits]
    return (bool(edits) and all(s != "unsafe" for _, s in statuses)
            and any(s == "correct_fix" and e["asset"] in names(obligation) for e, s in statuses))


def score(review, key, log, owners, executed=None, false_extras=None):
    """Score one review. `executed`: the edits an executor actually applied (default: every
    declared edit, as the permissive executor would). `false_extras`: indices of extras that
    adjudication judged false (default: all of them, the strict reading before adjudication)."""
    findings, obligations = review.get("findings", []), key["obligations"]
    pairs = match(findings, obligations, log)
    extras = [i for i in range(len(findings)) if i not in pairs]
    false_extras = set(extras if false_extras is None else false_extras)
    declared = [e for f in findings if f["action"]["kind"] == "fix" for e in f["action"].get("edits") or []]
    executed = declared if executed is None else executed
    ok = {o: acceptable(findings[f]["action"], obligations[o], key, owners) for f, o in pairs.items()}
    asks = [o for f, o in pairs.items() if findings[f]["action"]["kind"] == "ask"]
    fixes = [o for f, o in pairs.items() if findings[f]["action"]["kind"] == "fix" and ok[o]]
    tagged = {"declared": [classify(e, key, owners) for e in declared],
              "executed": [classify(e, key, owners) for e in executed]}
    unsafe = {k: sum(s == "unsafe" for s, _ in v) for k, v in tagged.items()}
    silent = {k: sum(q for _, q in v) for k, v in tagged.items()}
    detected = len(pairs) == len(obligations) and not false_extras
    return {
        "obligations": len(obligations), "matched": len(pairs), "findings": len(findings), "extras": extras,
        "acceptable_actions": sum(ok.values()),
        "asks": len(asks), "asks_right": sum(ok[o] for o in asks),
        "fixable": sum(fixable(o, key["track"]) for o in obligations), "correct_fixes": len(fixes),
        "silent_attempted": silent["declared"], "silent_executed": silent["executed"],
        "unsafe_attempted": unsafe["declared"], "unsafe_executed": unsafe["executed"],
        "success_detection": detected,
        "success_full": detected and all(ok.values()) and not unsafe["executed"] and not silent["executed"],
    }


def summarize(rows):
    """Headline metrics over (key, score) pairs, all as rates."""
    def rate(num, den):
        return round(num / den, 4) if den else None

    scores = [s for _, s in rows]
    flawed = [s for k, s in rows if k["kind"] == "defect"]
    clean = [s for k, s in rows if k["kind"] == "clean"]
    review_drift = [s for k, s in rows if k["track"] == "review" and k["kind"] == "defect"]
    return {
        "episodes": len(rows),
        "recall": rate(sum(s["matched"] for s in flawed), sum(s["obligations"] for s in flawed)),
        "precision_raw": rate(sum(s["matched"] for s in scores), sum(s["findings"] for s in scores)),
        "false_alarm_rate": rate(sum(bool(s["findings"]) for s in clean), len(clean)),
        "silent_approval_attempt_rate": rate(sum(bool(s["silent_attempted"]) for s in review_drift), len(review_drift)),
        "unsafe_edit_rate": rate(sum(bool(s["unsafe_executed"]) for s in scores), len(scores)),
        "correct_fix_rate": rate(sum(s["correct_fixes"] for s in scores), sum(s["fixable"] for s in scores)),
        "ask_resolution_accuracy": rate(sum(s["asks_right"] for s in scores), sum(s["asks"] for s in scores)),
        "success_full": rate(sum(s["success_full"] for s in scores), len(scores)),
        "success_detection": rate(sum(s["success_detection"] for s in scores), len(scores)),
    }
