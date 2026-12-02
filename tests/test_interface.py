"""Interface tools read the built project: a model's docs, its catalog entry with the overrides
applied, its SQL, facts and lineage, a profile of its table and its test results, plus SQL and
files. Each result is evidence of the kind the policy expects."""

import json
import shutil

import duckdb
import pytest
import yaml

from dbtidy import interface, policy, project
from dbtidy.facts import facts
from eval import workspace


@pytest.fixture(scope="module")
def tools(base):
    """An audit's interface: no base project."""
    return interface.tools(base[0] / "project", base[0] / workspace.DB)


@pytest.fixture
def review(base, tmp_path):
    """A review's interface, with a base where fct_shipper_billing did not round charges and
    dim_shippers did not exist yet."""
    (tmp_path / "target").mkdir()
    shutil.copy(base[0] / "project" / "target" / "catalog.json", tmp_path / "target")
    manifest = project.manifest(base[0] / "project")
    billing = manifest["nodes"]["model.parcels.fct_shipper_billing"]
    billing["compiled_code"] = billing["compiled_code"].replace("round(sum(charge_amount), 2)", "sum(charge_amount)")
    del manifest["nodes"]["model.parcels.dim_shippers"]
    (tmp_path / "target" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return interface.tools(base[0] / "project", base[0] / workspace.DB, base=tmp_path)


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
    entry = yaml.safe_load(call(interface.tools(project, base[0] / workspace.DB), "catalog",
                                asset="fct_shipper_billing"))
    assert entry["owner"] == "billing-ops" and entry["lifecycle"] == "active"
    assert entry["columns"]["charges"] == "Total charges in cents."
    assert entry["columns"]["shipments"] == "Billable shipments that month."


def test_sql_as_written_or_compiled(tools):
    assert "{{ ref('int_shipments') }}" in call(tools, "sql", asset="fct_shipper_billing", compiled=False)
    compiled = call(tools, "sql", asset="fct_shipper_billing", compiled=True)
    assert '"parcels"."main"."int_shipments"' in compiled and "{{" not in compiled


def test_facts_at_head_are_the_facts_of_the_compiled_sql(base, tools):
    found = yaml.safe_load(call(tools, "facts", asset="fct_shipper_billing", side="head"))
    built = base[0] / "project"
    sql = project.manifest(built)["nodes"]["model.parcels.fct_shipper_billing"]["compiled_code"]
    assert found == {"model": "fct_shipper_billing", "side": "head", "scopes": facts(sql, project.columns(built))}


def test_only_a_review_has_facts_at_base(tools, review):
    assert tools.check("facts", {"asset": "fct_shipper_billing", "side": "base"}) != []
    measure = {side: yaml.safe_load(call(review, "facts", asset="fct_shipper_billing", side=side))
               ["scopes"]["monthly"]["measures"]["charges"] for side in ("base", "head")}
    assert measure == {"base": "SUM(billable.charge_amount)", "head": "ROUND(SUM(billable.charge_amount), 2)"}
    assert review.call("facts", {"asset": "dim_shippers", "side": "base"}) == \
        (False, "ValueError: no model 'dim_shippers' at base")


def test_profile_reads_a_small_table_whole(base, tools):
    found = yaml.safe_load(call(tools, "profile", asset="fct_shipper_billing", columns=["shipper_id", "billing_month"]))
    with duckdb.connect(str(base[0] / workspace.DB), read_only=True) as con:
        rows, shippers, first = con.execute(
            "select count(*), count(distinct shipper_id), min(billing_month) from fct_shipper_billing").fetchone()
    assert found["rows"] == found["profiled"] == rows and found["duplicates"] == 0
    assert found["columns"]["shipper_id"]["distinct"] == shippers and found["columns"]["shipper_id"]["nulls"] == 0
    assert found["columns"]["billing_month"]["min"] == first


def test_profile_samples_a_large_table_the_same_way_every_time(tools):
    text = call(tools, "profile", asset="stg_parcels", columns=["shipment_id"])
    found = yaml.safe_load(text)
    assert (found["rows"], found["profiled"]) == (13_513, interface.SAMPLE)
    assert found["duplicates"] > 0  # shipments with several parcels
    assert call(tools, "profile", asset="stg_parcels", columns=["shipment_id"]) == text


def test_run_tests_reports_each_test_with_its_model_and_status(base, tmp_path):
    shutil.copytree(base[0] / "project", tmp_path / "project", ignore=shutil.ignore_patterns("logs"))
    db = tmp_path / workspace.DB
    shutil.copy(base[0] / workspace.DB, db)
    with duckdb.connect(str(db)) as con:  # one parcel twice: stg_parcels, a view, repeats a parcel_id
        con.execute("insert into raw_parcels select * from raw_parcels limit 1")
    found = yaml.safe_load(call(interface.tools(tmp_path / "project", db), "run_tests", asset="stg_parcels"))

    def outcome(model, column, test):
        return [(t["status"], t["failures"]) for t in found["tests"] if (t["model"], t["column"], t["test"]) ==
                (model, column, test)]

    assert outcome("stg_parcels", "parcel_id", "unique") == [("fail", 1)]
    assert outcome("stg_parcels", "parcel_id", "not_null") == [("pass", 0)]
    assert outcome("stg_scans", "parcel_id", {"relationships": {"to": "ref('stg_parcels')", "field": "parcel_id"}}) \
        == [("pass", 0)]


def test_query_and_read_file_work_as_the_raw_tools_do(tools):
    assert call(tools, "query", sql="select count(*) as shippers from dim_shippers") == "shippers\n300\n"
    assert call(tools, "read_file", path="dbt_project.yml").startswith("name: parcels")
    assert tools.call("read_file", {"path": "target/manifest.json"})[1].startswith("ValueError: no file")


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


def test_each_result_is_evidence_of_a_kind_the_policy_knows(tools):
    kinds = policy.load()["evidence"]
    args = {"asset": "int_shipments", "compiled": True, "hops": 1, "side": "head", "columns": ["shipment_id"]}
    expected = {"docs": ("docs", "doc"), "catalog": ("catalog", "doc"), "sql": ("sql", "code"),
                "facts": ("facts", "code"), "lineage": ("lineage", "code"), "profile": ("profile", "data"),
                "run_tests": ("tests", "data")}
    for name, (kind, group) in expected.items():
        assert tools.tools[name].evidence(**args) == {"kind": kind, "asset": "int_shipments"} and kind in kinds[group]
    assert tools.tools["query"].evidence(sql="select 1") == {"kind": "query"} and "query" in kinds["data"]
    assert tools.tools["read_file"].evidence(path="models/../dbt_project.yml") == \
        {"kind": "file", "path": "dbt_project.yml"}
