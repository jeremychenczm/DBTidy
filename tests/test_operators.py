"""The catalogs and the episodes generated from them are well formed. No dbt runs here;
eval/validate_episodes.py builds every episode and checks its data-level claims."""

import re
import shutil
from collections import defaultdict

import pytest

from eval import episodes, workspace

CATALOGS = {track: episodes.catalog(track) for track in episodes.TRACKS}
VARIANTS = [v for cat in CATALOGS.values() for v in cat["variants"]]
NOISE = CATALOGS["review"]["noise"]
GENERATED = {track: episodes.generate(track) for track in episodes.TRACKS}
ALL_EPISODES = [e for eps in GENERATED.values() for e in eps]
ISSUES = {"missing_metadata", "logic_drift", "grain_drift", "broken_claim", "lifecycle_drift"}
LABELS = re.compile("|".join(map(re.escape, [v["id"] for v in VARIANTS] + [n["id"] for n in NOISE] + sorted(ISSUES)))
                    + r"|\b[FA][1-8]\b|dbtidy", re.IGNORECASE)


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    path = tmp_path_factory.mktemp("catalog") / "base"
    workspace.copy_fixture(path)
    return path


def copy(base, tmp_path):
    shutil.copytree(base, tmp_path / "project")
    return tmp_path / "project"


def test_ids_are_unique_across_tracks():
    ids = [v["id"] for v in VARIANTS] + [n["id"] for n in NOISE]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("variant", VARIANTS, ids=lambda v: v["id"])
def test_every_surface_form_applies_to_the_fixture(variant, base, tmp_path):
    forms = max((len(e["with"]) for e in variant["edits"] if isinstance(e.get("with"), list)), default=1)
    for version in range(forms):
        project = copy(base, tmp_path / str(version))
        workspace.apply(project, [episodes.surface(e, version) for e in variant["edits"]])


def test_all_noise_applies_together(base, tmp_path):
    workspace.apply(copy(base, tmp_path), [e for n in NOISE for e in n["edits"]])


def test_obligations_match_kind_and_use_known_issue_types():
    for v in VARIANTS:
        assert (v["kind"] == "clean") == (not v["obligations"]), v["id"]
        for o in v["obligations"]:
            assert set(o["issues"]) <= ISSUES, v["id"]


def test_citations_resolve_to_documented_text():
    registry = episodes.load_yaml(episodes.REGISTRY)["models"]
    for episode in ALL_EPISODES:
        episodes.key(episode, registry, episodes.head_docs(episode))


def touched_config(variant):
    return any(f.startswith("macros/") or f == "dbt_project.yml" for f in episodes.touched(variant["edits"]))


def test_held_out_only_material_never_reaches_dev():
    review = {v["id"]: v for v in CATALOGS["review"]["variants"]}
    for v in CATALOGS["review"]["variants"]:
        if v["family"] == "F4" or (v["family"] == "F7" and touched_config(v)):
            assert v.get("heldout"), v["id"]
    for v in CATALOGS["audit"]["variants"]:
        if "pair" in v and review[v["pair"]].get("heldout"):
            assert v.get("heldout"), v["id"]
    for e in ALL_EPISODES:
        if e["variant"].get("heldout"):
            assert e["split"] == "heldout", e["id"]


@pytest.mark.parametrize("track", episodes.TRACKS)
def test_split_is_per_variant_and_dev_has_both_kinds(track):
    splits = defaultdict(set)
    for e in GENERATED[track]:
        splits[e["variant"]["id"]].add(e["split"])
    assert all(len(s) == 1 for s in splits.values())
    eligible = [v for v in CATALOGS[track]["variants"] if not v.get("heldout")]
    dev = {e["variant"]["id"] for e in GENERATED[track] if e["split"] == "dev"}
    for family in {v["family"] for v in eligible}:
        for kind in ("clean", "defect"):
            if any(v["family"] == family and v["kind"] == kind for v in eligible):
                assert any(v["id"] in dev for v in eligible if v["family"] == family and v["kind"] == kind), (family, kind)


def test_noise_never_touches_the_variant_files():
    noise = {n["id"]: n for n in NOISE}
    for e in GENERATED["review"]:
        for n in e["noise"]:
            assert not episodes.touched(noise[n]["edits"]) & episodes.touched(e["variant"]["edits"]), e["id"]


def test_audit_scope_holds_every_debt_site_and_nothing_downstream_of_it():
    children = episodes.lineage()
    for e in GENERATED["audit"]:
        v = e["variant"]
        scope = set(e["scope"])
        for o in v["obligations"]:
            assert o["asset"] in scope, e["id"]
        sites = set(v["scope"]) | set(v["expect"].get("changes", []))
        assert not (scope - set(v["scope"])) & (sites | episodes.downstream(sites, children)), e["id"]


@pytest.mark.parametrize("track", episodes.TRACKS)
def test_written_episodes_are_current(track):
    written = {spec["id"]: (spec, key) for spec, key in episodes.load(track)}
    assert set(written) == {e["id"] for e in GENERATED[track]}
    for e in GENERATED[track]:
        spec, key = written[e["id"]]
        assert spec["edits"] == e["edits"] and key["variant"] == e["variant"]["id"], e["id"]
        assert spec.get("scope") == e.get("scope"), e["id"]


def test_what_agents_see_carries_no_labels():
    for spec, _ in episodes.load("review"):
        text = (episodes.EPISODES / "review" / spec["pr"]).read_text(encoding="utf-8")
        assert text and not LABELS.search(text), spec["id"]
    for spec, _ in episodes.load("audit"):
        written = "".join(e.get("create", "") + str(e.get("with", "")) for e in spec["edits"])
        assert not LABELS.search(written + " ".join(spec["scope"])), spec["id"]
