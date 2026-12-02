"""Facts summarise compiled SQL per scope. Shorthand does not change them, a measure shows its
expression, and the inside of a CASE or COALESCE stays hidden. A model's grouping keys are traced
to its output columns."""

from dbtidy.facts import facts, keys

COLUMNS = {"db": {"main": {
    "shipments": {"shipment_id": "INTEGER", "shipper_id": "INTEGER", "status": "VARCHAR", "weight": "DOUBLE"},
    "rates": {"shipment_id": "INTEGER", "rate": "DOUBLE"},
}}}

SQL = """
with source as (select * from db.main.shipments),
charged as (
    select
        source.shipper_id,
        rates.rate * source.weight as charge,
        case when status = 'lost' then 0 else 1 end as billable,
        coalesce(rates.rate, 0) as rate
    from source
    left join db.main.rates on source.shipment_id = rates.shipment_id
    where status <> 'void'
),
totals as (
    select shipper_id, sum(charge) as charges from charged group by shipper_id
)
select * from totals
"""


def test_each_cte_and_the_final_select_is_a_scope():
    assert facts(SQL, COLUMNS) == {
        "source": {"sources": ["shipments"], "filters": [], "joins": [], "grouping": [], "measures": {},
                   "columns": ["shipment_id", "shipper_id", "status", "weight"]},
        "charged": {"sources": ["source", "rates"], "filters": ["source.status <> 'void'"],
                    "joins": [{"type": "LEFT", "source": "rates", "on": "source.shipment_id = rates.shipment_id"}],
                    "grouping": [],
                    "measures": {"charge": "rates.rate * source.weight", "billable": "case(...)", "rate": "coalesce(...)"},
                    "columns": ["shipper_id", "charge", "billable", "rate"]},
        "totals": {"sources": ["charged"], "filters": [], "joins": [], "grouping": ["charged.shipper_id"],
                   "measures": {"charges": "SUM(charged.charge)"}, "columns": ["shipper_id", "charges"]},
        "main": {"sources": ["totals"], "filters": [], "joins": [], "grouping": [], "measures": {},
                 "columns": ["shipper_id", "charges"]},
    }


def test_shorthand_does_not_change_the_facts():
    spelled_out = (SQL.replace("select * from db.main.shipments",
                               "select shipment_id, shipper_id, status, weight from db.main.shipments")
                   .replace("left join", "left outer join")
                   .replace("where status", "where source.status"))
    assert facts(spelled_out, COLUMNS) == facts(SQL, COLUMNS)


def test_a_measure_change_shows_and_a_mapping_change_does_not():
    before = facts(SQL, COLUMNS)["charged"]["measures"]
    measure = facts(SQL.replace("rates.rate * source.weight", "rates.rate * ceil(source.weight)"), COLUMNS)
    mapping = facts(SQL.replace("when status = 'lost' then 0", "when status = 'late' then 0"), COLUMNS)
    assert measure["charged"]["measures"]["charge"] == "rates.rate * CEIL(source.weight)"
    assert mapping["charged"]["measures"] == before


def test_a_join_without_a_type_is_inner_and_an_alias_is_kept():
    sql = "select s.status from db.main.shipments as s join db.main.rates as r on s.shipment_id = r.shipment_id"
    main = facts(sql, COLUMNS)["main"]
    assert main["sources"] == ["shipments AS s", "rates AS r"]
    assert main["joins"] == [{"type": "INNER", "source": "rates AS r", "on": "s.shipment_id = r.shipment_id"}]


def test_sql_without_ctes_is_one_main_scope():
    assert facts("select * from db.main.rates where rate > 1", COLUMNS) == {
        "main": {"sources": ["rates"], "filters": ["rates.rate > 1"], "joins": [], "grouping": [], "measures": {},
                 "columns": ["shipment_id", "rate"]}}


def test_grouping_keys_are_traced_to_the_output_columns():
    assert keys(SQL, COLUMNS) == ["shipper_id"]
    renamed = SQL.replace("select * from totals", "select shipper_id as shipper, charges from totals")
    assert keys(renamed, COLUMNS) == ["shipper"]
    by_expression = "select cast(weight as int) as w, count(*) as n from db.main.shipments group by cast(weight as int)"
    assert keys(by_expression, COLUMNS) == ["w"]


def test_grouping_keys_that_cannot_be_traced_are_none():
    assert keys("select * from db.main.rates", COLUMNS) is None
    assert keys(SQL.replace("select * from totals", "select charges from totals"), COLUMNS) is None
    assert keys(SQL.replace("select * from totals", "select * from totals join db.main.rates on true"), COLUMNS) is None
    assert keys("select status, count(*) as n from db.main.shipments group by status, shipper_id", COLUMNS) is None
