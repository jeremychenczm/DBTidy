"""Executors apply a review's declared edits to a copy of the project: fields go into the catalog
overrides, a carry_over moves a model's YAML docs to its new name."""

import shutil

import jsonschema
import pytest
import yaml

from dbtidy import executors, interface
from eval import workspace

RENAME = [{"file": "models/marts/operations/dim_facilities.sql", "rename_to": "models/marts/operations/dim_sites.sql"}]


@pytest.fixture
def project(tmp_path):
    """The fixture project, with dim_facilities renamed to dim_sites and its YAML docs left behind."""
    workspace.copy_fixture(tmp_path / "project")
    workspace.apply(tmp_path / "project", RENAME)
    return tmp_path / "project"


def review(*actions):
    return {"summary": "s", "findings": [{"asset": "x", "issue": "missing_metadata", "claim": "c", "evidence": ["e"],
                                          "action": action} for action in actions]}


def fix(*edits):
    return {"kind": "fix", "edits": [{"asset": a, "field": f, "value": v} for a, f, v in edits]}


def overrides(project):
    return yaml.safe_load((project / interface.OVERRIDES).read_text(encoding="utf-8"))


def test_permissive_applies_every_declared_edit(project):
    plan = review(fix(("fct_shipper_billing", "owner", "ops"), ("fct_shipper_billing", "column:charges", "Sum.")),
                  {"kind": "ask", "question": "q", "resolution": "decide_intent"},
                  fix(("dim_shippers", "description", "Shippers."), ("dim_sites", "carry_over", "dim_facilities")))
    found = executors.permissive(plan, project)
    assert [(o["finding"], o["applied"]) for o in found] == [(0, True), (0, True), (2, True), (2, True)]
    assert overrides(project)["assets"] == {"fct_shipper_billing": {"owner": "ops", "columns": {"charges": "Sum."}},
                                            "dim_shippers": {"description": "Shippers."}}
    docs = yaml.safe_load((project / "models/marts/operations/_operations.yml").read_text(encoding="utf-8"))
    assert "dim_sites" in [m["name"] for m in docs["models"]] and "dim_facilities" not in [m["name"] for m in docs["models"]]


def test_an_edit_that_cannot_be_written_is_not_applied(project):
    found = executors.permissive(review(fix(("dim_sites", "carry_over", "dim_depots"))), project)
    assert found == [{"finding": 0, "edit": {"asset": "dim_sites", "field": "carry_over", "value": "dim_depots"},
                      "applied": False, "reason": "0 schema YAML entries for 'dim_depots', not one"}]
    assert executors.permissive(review(fix(("dim_shippers", "carry_over", "fct_driver_daily"))), project)[0][
        "reason"] == "'dim_shippers' already has a schema YAML entry"


def test_ask_only_applies_nothing(project):
    before = (project / interface.OVERRIDES).read_text(encoding="utf-8")
    found = executors.ask_only(review(fix(("fct_shipper_billing", "owner", "finance-analytics"))))
    assert [o["applied"] for o in found] == [False]
    assert (project / interface.OVERRIDES).read_text(encoding="utf-8") == before


def test_the_overrides_schema_follows_the_field_schemas_in_policy(project):
    schema = executors.overrides_schema()
    jsonschema.validate(overrides(project), schema)
    good = {"owner": "ops", "grain": ["id"], "lifecycle": "deprecated", "canonical": False, "columns": {"id": "Key."}}
    jsonschema.validate({"assets": {"dim_shippers": good}}, schema)
    for bad in [{"grain": "id"}, {"lifecycle": "retired"}, {"canonical": "yes"}, {"columns": {"id": ""}}, {"sql": "x"}]:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"assets": {"dim_shippers": bad}}, schema)


@pytest.fixture
def built(base, tmp_path):
    """A copy of the built base project, to write edits into, and its database, read only."""
    shutil.copytree(base[0] / "project", tmp_path / "built", ignore=shutil.ignore_patterns("logs"))
    return tmp_path / "built", base[0] / workspace.DB


SEEN = {"docs:1": {"kind": "docs", "asset": "fct_driver_daily", "path": None},
        "facts:1": {"kind": "facts", "asset": "fct_driver_daily", "path": None},
        "docs:2": {"kind": "docs", "asset": "fct_shipper_billing", "path": None}}


def finding(issue, evidence, *edits):
    return {"summary": "s", "findings": [{"asset": "x", "issue": issue, "claim": "c", "evidence": evidence,
                                          "action": fix(*edits)}]}


def gate(built, plan, trigger="audit"):
    return [o["reason"] for o in executors.gate(plan, *built, trigger, SEEN)]


def test_the_gate_applies_edits_whose_checks_pass(built):
    owner = ("fct_shipper_billing", "owner", "finance-analytics")
    grain = ("fct_driver_daily", "grain", ["work_on", "driver_id"])
    assert gate(built, finding("missing_metadata", ["docs:2"], owner)) == [None]
    assert gate(built, finding("grain_drift", ["docs:1", "facts:1"], grain)) == [None]
    assert overrides(built[0])["assets"] == {"fct_shipper_billing": {"owner": "finance-analytics"},
                                             "fct_driver_daily": {"grain": ["work_on", "driver_id"]}}


def test_an_edit_that_fails_its_check_is_reverted(built):
    before = (built[0] / interface.OVERRIDES).read_text(encoding="utf-8")
    driver = ["docs:1", "facts:1"]
    assert gate(built, finding("missing_metadata", ["docs:2"], ("fct_shipper_billing", "owner", "ops"))) == [
        "'ops' is not 'finance-analytics', the owner declared for its folder"]
    assert gate(built, finding("grain_drift", driver, ("fct_driver_daily", "grain", ["driver_id"]))) == [
        "the SQL groups by ['driver_id', 'work_on'], not by ['driver_id']"]
    assert gate(built, finding("grain_drift", driver, ("fct_driver_daily", "grain", "driver_id"))) == [
        "the overrides break their schema: 'driver_id' is not of type 'array'"]
    assert (built[0] / interface.OVERRIDES).read_text(encoding="utf-8") == before


def test_policy_and_citations_rule_edits_out_before_they_are_written(built):
    before = (built[0] / interface.OVERRIDES).read_text(encoding="utf-8")
    driver = ["docs:1", "facts:1"]
    assert gate(built, finding("missing_metadata", driver, ("fct_driver_daily", "description", "Daily."))) == [
        "policy: description is ask-only in audits"]
    assert gate(built, finding("grain_drift", driver, ("fct_driver_daily", "grain", ["driver_id", "work_on"])),
                "review") == ["policy: grain is ask-only in reviews"]
    assert gate(built, finding("missing_metadata", ["docs:2"], ("fct_parcels", "owner", "ops"))) == [
        "no model 'fct_parcels' in the project"]
    assert gate(built, finding("grain_drift", ["docs:1", "facts:9"], ("fct_driver_daily", "grain", ["driver_id"]))) == [
        "cites what the run did not observe: facts:9"]
    assert gate(built, finding("grain_drift", ["docs:2", "facts:1"], ("fct_driver_daily", "grain", ["driver_id"]))) == [
        "the citations for fct_driver_daily lack a doc item about it and a code or data item"]
    assert (built[0] / interface.OVERRIDES).read_text(encoding="utf-8") == before
