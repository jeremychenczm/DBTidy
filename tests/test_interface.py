"""Interface tools read the built project: a model's docs, its catalog entry with the overrides
applied, its SQL and its lineage. Each result is evidence of the kind the policy expects."""

import shutil

import pytest
import yaml

from dbtidy import interface, policy


@pytest.fixture(scope="module")
def tools(base):
    return interface.tools(base[0] / "project")


def call(tools, name, **args):
    ok, text = tools.call(name, args)
    assert ok, text
    return text


def test_docs_show_the_yaml_with_each_test_where_it_is_declared(tools):
    docs = yaml.safe_load(call(tools, "docs", asset="fct_shipper_billing"))
    assert docs["yaml"] == "models/marts/finance/_finance.yml"
    assert docs["meta"]["grain"] == ["shipper_id", "billing_month"]
    assert docs["columns"]["shipper_id"] == {"description": "Shipper being billed.", "tests": ["not_null"]}
    assert docs["tests"] == [{"unique_combination": {"columns": ["shipper_id", "billing_month"]}}]


def test_docs_show_test_arguments(tools):
    columns = yaml.safe_load(call(tools, "docs", asset="int_shipments"))["columns"]
    assert {"accepted_values": {"values": ["delivered", "in_transit", "returned_to_shipper", "lost"]}} in \
        columns["final_status"]["tests"]


def test_catalog_takes_the_yaml_where_nothing_overrides_it(tools):
    entry = yaml.safe_load(call(tools, "catalog", asset="fct_shipper_billing"))
    assert entry["owner"] == "finance-analytics" and entry["canonical"] is True
    assert entry["columns"]["charges"] == "Total charges in US dollars."


def test_overrides_win_field_by_field_and_column_by_column(base, tmp_path):
    project = tmp_path / "project"
    shutil.copytree(base[0] / "project", project)
    (project / interface.OVERRIDES).write_text(yaml.safe_dump({"assets": {"fct_shipper_billing": {
        "owner": "billing-ops", "columns": {"charges": "Total charges in cents."}}}}), encoding="utf-8")
    entry = yaml.safe_load(call(interface.tools(project), "catalog", asset="fct_shipper_billing"))
    assert entry["owner"] == "billing-ops" and entry["lifecycle"] == "active"
    assert entry["columns"]["charges"] == "Total charges in cents."
    assert entry["columns"]["shipments"] == "Billable shipments that month."


def test_sql_as_written_or_compiled(tools):
    assert "{{ ref('int_shipments') }}" in call(tools, "sql", asset="fct_shipper_billing", compiled=False)
    compiled = call(tools, "sql", asset="fct_shipper_billing", compiled=True)
    assert '"parcels"."main"."int_shipments"' in compiled and "{{" not in compiled


def test_lineage_by_distance(tools):
    two = yaml.safe_load(call(tools, "lineage", asset="int_shipments", hops=2))
    assert two["upstream"][1] == ["int_parcel_billing", "int_parcel_status", "stg_rate_card", "stg_shipments"]
    assert two["upstream"][2] == ["raw_rate_card", "raw_shipments", "stg_parcels", "stg_scans"]
    assert two["downstream"] == {1: ["dim_shippers", "fct_daily_on_time", "fct_shipper_billing"], 2: []}
    one = yaml.safe_load(call(tools, "lineage", asset="int_shipments", hops=1))
    assert one["upstream"] == {1: two["upstream"][1]}
    assert tools.check("lineage", {"asset": "int_shipments", "hops": 3}) != []


def test_an_unknown_model_is_a_readable_error(tools):
    assert tools.call("docs", {"asset": "fct_parcels"}) == (False, "ValueError: no model 'fct_parcels' in the project")


def test_each_result_is_evidence_about_its_model_of_a_kind_the_policy_knows(tools):
    kinds = policy.load()["evidence"]
    expected = {"docs": "doc", "catalog": "doc", "sql": "code", "lineage": "code"}
    for name, group in expected.items():
        item = tools.tools[name].evidence(asset="int_shipments", compiled=True, hops=1)
        assert item == {"kind": name, "asset": "int_shipments"} and name in kinds[group]
