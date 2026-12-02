"""Executors apply a review's declared edits to a copy of the project: fields go into the catalog
overrides, a carry_over moves a model's YAML docs to its new name."""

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
