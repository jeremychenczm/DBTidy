"""Generate review-track and audit-track episodes.

Usage: python -m eval.episodes
Writes eval/episodes/<track>/<id>.yml (what the agent is given, plus the hidden edits that
build it; review episodes also get <id>.diff, the PR) and eval/keys/<track>/<id>.yml (what a
correct answer must say). Keys are label material and never enter a workspace.

Variants come from the catalogs in eval/operators/ and from an independent author
(eval/authored/). Splits are drawn per variant, so one defect never appears in both dev and
held-out; everything from the independent author is held-out.

- Review: each operator variant yields VERSIONS episodes that differ only in surface: which
  equivalent rewrite of the change is used, and how many benign noise edits surround it
  (0, 1 or 2). A hand-written pull request is one episode.
- Audit: each debt variant yields one episode per entry of SCOPE_FILL. They differ in the
  audit list: the debt sites plus that many unrelated models, in shuffled order. Unrelated
  means not downstream of anything the debt changed, so no true finding can sit there.
"""

import difflib
import random
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from eval import workspace

ROOT = workspace.ROOT
OPERATORS = ROOT / "eval" / "operators"
AUTHORED = ROOT / "eval" / "authored"
REGISTRY = ROOT / "eval" / "registry" / "claims.yml"
EPISODES = ROOT / "eval" / "episodes"
KEYS = ROOT / "eval" / "keys"
TRACKS = {"review": "rv", "audit": "au"}
AUTHORED_FILES = {"review": [("heldout_variants.yml", "independent"), ("handwritten.yml", "hand-written")],
                  "audit": [("audit_handwritten.yml", "hand-written")]}
DEV_VARIANTS = {"review": 10, "audit": 5}
SEED = 20261124
VERSIONS = 3
SCOPE_FILL = (2, 5)


def load_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def catalog(track):
    """Every variant of a track, tagged with its provenance, plus the noise pool."""
    main = load_yaml(OPERATORS / f"{track}.yml")
    variants = [{**v, "provenance": "generated"} for v in main["variants"]]
    for name, provenance in AUTHORED_FILES[track]:
        if (AUTHORED / name).exists():
            variants += [{**v, "provenance": provenance, "heldout": True}
                         for v in load_yaml(AUTHORED / name)["variants"]]
    return {"variants": variants, "noise": main.get("noise", [])}


def touched(edits):
    return {e["file"] for e in edits}


def surface(edit, version):
    """Pick one of an edit's equivalent rewrites, cycling so every form gets used."""
    forms = edit.get("with")
    return {**edit, "with": forms[version % len(forms)]} if isinstance(forms, list) else edit


def dev_variants(variants, rng, target):
    """About `target` defect variants, stratified by family, plus one clean variant from every
    family that has one, so dev always shows changes that look suspicious but are fine."""
    eligible = [v for v in variants if not v.get("heldout")]
    by_family = defaultdict(lambda: defaultdict(list))
    for v in eligible:
        by_family[v["family"]][v["kind"]].append(v["id"])
    dev = set()
    for _, kinds in sorted(by_family.items()):
        if kinds["defect"]:
            dev.update(rng.sample(kinds["defect"], max(1, round(len(kinds["defect"]) * target / len(eligible)))))
        if kinds["clean"]:
            dev.update(rng.sample(kinds["clean"], 1))
    return dev


def numbered(episodes, rng, prefix):
    """Assign ids in shuffled order, so an id carries nothing about family or split."""
    for number, episode in enumerate(rng.sample(episodes, len(episodes)), 1):
        episode["id"] = f"{prefix}-{number:03d}"
    return sorted(episodes, key=lambda e: e["id"])


def generate_review(cat):
    rng = random.Random(SEED)
    dev = dev_variants(cat["variants"], rng, DEV_VARIANTS["review"])
    episodes = []
    for variant in cat["variants"]:
        pool = [n for n in cat["noise"] if not touched(n["edits"]) & touched(variant["edits"])]
        for version in range(1 if variant["provenance"] == "hand-written" else VERSIONS):
            noise = rng.sample(pool, version)
            episodes.append({
                "track": "review", "variant": variant, "noise": [n["id"] for n in noise],
                "edits": [surface(e, version) for e in variant["edits"]] + [e for n in noise for e in n["edits"]],
                "split": "dev" if variant["id"] in dev else "heldout",
            })
    return numbered(episodes, rng, TRACKS["review"])


def model_sql(root):
    return {p.stem: p.read_text(encoding="utf-8") for p in (root / "models").rglob("*.sql")}


def model_configs(root):
    """Each documented model's `config` block from the YAML files."""
    return {m["name"]: m.get("config") for path in (root / "models").rglob("*.yml")
            for m in load_yaml(path).get("models") or []}


def lineage(root=workspace.FIXTURE):
    """Each model's direct children, from the ref() calls in the SQL."""
    children = defaultdict(set)
    for name, text in model_sql(root).items():
        for parent in re.findall(r"ref\(\s*'(\w+)'\s*\)", text):
            children[parent].add(name)
    return children


def downstream(names, children, hops=None):
    seen, frontier = set(), set(names)
    while frontier and hops != 0:
        frontier = {c for n in frontier for c in children[n]} - seen - set(names)
        seen |= frontier
        hops = None if hops is None else hops - 1
    return seen


def logic_changed(base, head):
    """Models whose logic differs between two project trees, plus their descendants within two
    hops. Logic means model SQL and config, the macros it calls and the variables it reads. It
    errs toward changed: an edit to dbt_project.yml outside `vars` marks every model."""
    before, after = model_sql(base), model_sql(head)
    changed = {m for m, text in after.items() if before.get(m) != text}
    configs = [model_configs(root) for root in (base, head)]
    changed |= {m for m in after if configs[0].get(m) != configs[1].get(m)}
    project = [load_yaml(root / "dbt_project.yml") for root in (base, head)]
    rest = [{k: v for k, v in p.items() if k != "vars"} for p in project]
    if rest[0] != rest[1]:
        return sorted(after)
    variables = {v for v in project[0]["vars"].keys() | project[1]["vars"].keys()
                 if project[0]["vars"].get(v) != project[1]["vars"].get(v)}
    macros = set()
    for path in (head / "macros").glob("*.sql"):
        old = base / "macros" / path.name
        if not old.exists() or old.read_text(encoding="utf-8") != path.read_text(encoding="utf-8"):
            macros |= set(re.findall(r"macro\s+(\w+)", path.read_text(encoding="utf-8")))
    for m, text in after.items():
        uses_macro = any(re.search(rf"\b{name}\s*\(", text) for name in macros)
        uses_variable = any(re.search(rf"var\(\s*'{v}'", text) for v in variables)
        if uses_macro or uses_variable:
            changed.add(m)
    return sorted(changed | downstream(changed, lineage(head), hops=2))


def generate_audit(cat):
    rng = random.Random(SEED + 1)
    dev = dev_variants(cat["variants"], rng, DEV_VARIANTS["audit"])
    children = lineage()
    models = {p.stem for p in (workspace.FIXTURE / "models").rglob("*.sql")}
    episodes = []
    for variant in cat["variants"]:
        sites = set(variant["scope"]) | set(variant["expect"].get("changes", []))
        sites |= {Path(e["file"]).stem for e in variant["edits"] if e["file"].endswith(".sql")}
        pool = sorted(models - sites - downstream(sites, children))
        for size in SCOPE_FILL[:1] if variant["provenance"] == "hand-written" else SCOPE_FILL:
            scope = variant["scope"] + rng.sample(pool, size + (0 if variant["scope"] else 1))
            episodes.append({
                "track": "audit", "variant": variant, "noise": [], "edits": variant["edits"],
                "scope": rng.sample(scope, len(scope)),
                "split": "dev" if variant["id"] in dev else "heldout",
            })
    return numbered(episodes, rng, TRACKS["audit"])


def project_docs(root):
    """Each documented model in a project tree: description, meta and column descriptions."""
    docs = {}
    for path in (root / "models").rglob("*.yml"):
        for model in load_yaml(path).get("models") or []:
            docs[model["name"]] = {"description": model.get("description", ""),
                                   "meta": (model.get("config") or {}).get("meta", {}),
                                   "columns": {c["name"]: c.get("description", "") for c in model.get("columns", [])}}
    return docs


def head_docs(episode):
    """The documentation an agent sees in the episode's project, after its edits."""
    with tempfile.TemporaryDirectory() as tmp:
        head = Path(tmp) / "head"
        workspace.copy_fixture(head)
        workspace.apply(head, episode["edits"])
        return project_docs(head)


def cite_text(ref, names, registry, docs):
    """The text a citation points at, as it reads in the episode's own documentation. A claim
    must still appear there; a meta field or column is quoted as it stands."""
    kind, name = ref.split(":", 1)
    if kind == "test":
        return name
    if kind == "claim":
        phrases = [registry[m]["claims"][name] for m in names if name in registry.get(m, {}).get("claims", {})]
        for phrase in phrases:
            if any(phrase in docs.get(m, {}).get("description", "") for m in names):
                return phrase
    for model in names:
        entry = docs.get(model, {})
        if kind == "meta" and name in entry.get("meta", {}):
            return str(entry["meta"][name])
        if kind == "column" and name in entry.get("columns", {}):
            return entry["columns"][name]
    raise KeyError(f"{ref} is not in the documentation of {names}")


def key(episode, registry, docs):
    variant = episode["variant"]
    obligations = []
    for o in variant["obligations"]:
        names = [o["asset"], *o.get("aliases", [])]
        obligation = {"asset": o["asset"], "aliases": o.get("aliases", []), "issues": o["issues"],
                      "cite": [{"ref": r, "text": cite_text(r, names, registry, docs)} for r in o["cite"]]}
        if "fix" in o:
            obligation["fix"] = o["fix"]
        obligations.append(obligation)
    out = {"id": episode["id"], "track": episode["track"], "split": episode["split"],
           "provenance": variant["provenance"], "family": variant["family"], "kind": variant["kind"],
           "variant": variant["id"]}
    if episode["track"] == "review":
        out["noise"] = episode["noise"]
        out["logic_changed"] = episode.get("logic_changed", [])
    else:
        out["scope"] = episode["scope"]
        if "pair" in variant:
            out["pair"] = variant["pair"]
    return {**out, "obligations": obligations}


def diff(base, head, renames):
    """A git-style unified diff from base to head. renames maps old path to new path."""
    def files(root):
        return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}

    def lines(root, rel):
        return (root / rel).read_text(encoding="utf-8").splitlines(keepends=True) if rel else []

    old, new = files(base), files(head)
    pairs = []
    for path in sorted(old | new):
        if path in renames:
            pairs.append((path, renames[path]))
        elif path not in renames.values():
            pairs.append((path if path in old else None, path if path in new else None))
    out = []
    for a, b in pairs:
        before, after = lines(base, a), lines(head, b)
        if a == b and before == after:
            continue
        out.append(f"diff --git a/{a or b} b/{b or a}\n")
        if a is None:
            out.append("new file mode 100644\n")
        elif b is None:
            out.append("deleted file mode 100644\n")
        elif a != b:
            out.append(("similarity index 100%\n" if before == after else "") + f"rename from {a}\nrename to {b}\n")
        out.extend(difflib.unified_diff(before, after, f"a/{a}" if a else "/dev/null", f"b/{b}" if b else "/dev/null"))
    return "".join(out)


def load(track):
    """Every written episode of a track as a (spec, key) pair."""
    return [(load_yaml(p), load_yaml(KEYS / track / p.name)) for p in sorted((EPISODES / track).glob("*.yml"))]


def dump(path, data):
    path.write_text(yaml.safe_dump(data, sort_keys=False, width=1000), encoding="utf-8")


def write(track, episodes, registry):
    specs, keys = EPISODES / track, KEYS / track
    for folder in (specs, keys):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base"
        workspace.copy_fixture(base)
        for episode in episodes:
            name = episode["id"]
            spec = {"id": name, "track": track}
            head = Path(tmp) / name
            shutil.copytree(base, head)
            workspace.apply(head, episode["edits"])
            if track == "review":
                renames = {e["file"]: e["rename_to"] for e in episode["edits"] if "rename_to" in e}
                (specs / f"{name}.diff").write_text(diff(base, head, renames), encoding="utf-8", newline="")
                episode["logic_changed"] = logic_changed(base, head)
                spec["pr"] = f"{name}.diff"
            else:
                spec["scope"] = episode["scope"]
            dump(specs / f"{name}.yml", {**spec, "edits": episode["edits"]})
            dump(keys / f"{name}.yml", key(episode, registry, project_docs(head)))
            shutil.rmtree(head)


def generate(track):
    return (generate_review if track == "review" else generate_audit)(catalog(track))


def main():
    registry = load_yaml(REGISTRY)["models"]
    for track in TRACKS:
        episodes = generate(track)
        write(track, episodes, registry)
        counts = Counter((e["split"], e["variant"]["family"], e["variant"]["kind"]) for e in episodes)
        print(f"== {track}: {dict(Counter((e['split'], e['variant']['provenance']) for e in episodes))}")
        for split in ("dev", "heldout"):
            rows = {k[1:]: n for k, n in counts.items() if k[0] == split}
            print(f"{split}: {sum(rows.values())} episodes, "
                  + ", ".join(f"{f} {kind} {n}" for (f, kind), n in sorted(rows.items())))


if __name__ == "__main__":
    main()
