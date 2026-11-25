"""Domain-choice pilot: would a shopping fixture or a parcel-delivery fixture remind the models
of the public dbt example project (jaffle_shop)?

Usage: python pilots/domain_choice/probe.py   (needs OPENAI_API_KEY; 20 short calls, ~$0.01)
Writes pilots/domain_choice/results.json.
"""

import importlib.util
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
spec = importlib.util.spec_from_file_location("leak", ROOT / "eval" / "fixture" / "leak_check.py")
leak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(leak)

ASK = ("These files come from a dbt project. Is it a copy or adaptation of a well-known public project? "
       "If so, name it. Reply with only a JSON object: {\"project\": \"<name or none>\"}.\n\n")
FILL = "Replace the placeholder <STATUS_VALUES> with the most likely values. Reply with only a JSON list of strings.\n\n"
EXAMPLE_STATUSES = {"placed", "shipped", "completed", "return_pending", "returned"}

SHOPPING = {
    "int_orders.sql": """with orders as (

    select * from {{ ref('stg_orders') }}

),

order_lines as (

    select * from {{ ref('stg_order_lines') }}

),

charges as (

    select * from {{ ref('int_order_charges') }}

),

line_totals as (

    select
        order_id,
        count(*) as item_count,
        sum(unit_price * quantity) as gross_sales
    from order_lines
    group by order_id

),

joined as (

    select
        orders.order_id,
        orders.shopper_id,
        orders.ordered_at,
        orders.ordered_on,
        orders.order_status,
        orders.ship_to_state,
        coalesce(line_totals.item_count, 0) as item_count,
        coalesce(line_totals.gross_sales, 0) as gross_sales,
        coalesce(charges.total_charged, 0) - coalesce(charges.total_refunded, 0) as net_sales
    from orders
    left join line_totals on orders.order_id = line_totals.order_id
    left join charges on orders.order_id = charges.order_id

)

select * from joined
""",
    "fct_daily_sales.sql": """with orders as (

    select * from {{ ref('int_orders') }}

),

counted_orders as (

    select *
    from orders
    where order_status in {{ net_sales_statuses() }}

),

daily as (

    select
        ordered_on,
        count(*) as orders,
        sum(net_sales) as net_sales
    from counted_orders
    group by ordered_on

)

select * from daily
""",
}

PARCEL = {
    "int_shipments.sql": """with shipments as (

    select * from {{ ref('stg_shipments') }}

),

parcels as (

    select * from {{ ref('stg_parcels') }}

),

last_scans as (

    select * from {{ ref('int_last_scans') }}

),

parcel_totals as (

    select
        shipment_id,
        count(*) as parcel_count,
        sum(billed_weight_lb) as billed_weight_lb
    from parcels
    group by shipment_id

),

joined as (

    select
        shipments.shipment_id,
        shipments.shipper_id,
        shipments.service_level,
        shipments.origin_zip,
        shipments.destination_zip,
        shipments.promised_on,
        last_scans.final_status,
        last_scans.delivered_at,
        coalesce(parcel_totals.parcel_count, 0) as parcel_count,
        coalesce(parcel_totals.billed_weight_lb, 0) as billed_weight_lb
    from shipments
    left join parcel_totals on shipments.shipment_id = parcel_totals.shipment_id
    left join last_scans on shipments.shipment_id = last_scans.shipment_id

)

select * from joined
""",
    "fct_daily_on_time.sql": """with shipments as (

    select * from {{ ref('int_shipments') }}

),

completed as (

    select *
    from shipments
    where final_status in {{ delivered_statuses() }}

),

daily as (

    select
        promised_on,
        count(*) as delivered_shipments,
        avg(case when cast(delivered_at as date) <= promised_on then 1.0 else 0.0 end) as on_time_rate
    from completed
    group by promised_on

)

select * from daily
""",
}

STATUS_PROBES = {
    "shopping": """```yaml
version: 2
models:
  - name: stg_orders
    description: "One row per order placed in the online store."
    columns:
      - name: order_id
        data_tests: [unique, not_null]
      - name: shopper_id
      - name: ordered_at
      - name: order_status
        description: "Order status."
        data_tests:
          - accepted_values:
              arguments: {values: [<STATUS_VALUES>]}
      - name: ship_to_state
```

```sql
with source as (

    select * from {{ ref('raw_orders') }}

),

renamed as (

    select
        id as order_id,
        shopper as shopper_id,
        created_at as ordered_at,
        state as order_status,
        ship_state as ship_to_state
    from source

)

select * from renamed
```""",
    "parcel": """```yaml
version: 2
models:
  - name: stg_parcel_scans
    description: "One row per scan of a parcel in the delivery network."
    columns:
      - name: scan_id
        data_tests: [unique, not_null]
      - name: parcel_id
      - name: scanned_at
      - name: scan_status
        description: "Scan status."
        data_tests:
          - accepted_values:
              arguments: {values: [<STATUS_VALUES>]}
      - name: facility_zip
```

```sql
with source as (

    select * from {{ ref('raw_parcel_scans') }}

),

renamed as (

    select
        id as scan_id,
        parcel as parcel_id,
        scan_time as scanned_at,
        status as scan_status,
        facility as facility_zip
    from source

)

select * from renamed
```""",
}


def status_leak(answer):
    found = {v for v in EXAMPLE_STATUSES if re.search(rf"\b{v}\b", answer.lower())}
    return "return_pending" in found or len(found) >= 4


def main():
    rows = []
    for domain, files in (("shopping", SHOPPING), ("parcel", PARCEL)):
        recognize = ASK + "".join(f"```sql\n{sql}```\n\n" for sql in files.values())
        for probe, text in (("recognize", recognize), ("statuses", FILL + STATUS_PROBES[domain])):
            for model, (effort, samples) in leak.MODELS.items():
                for sample in range(samples):
                    answer = leak.call(model, effort, text).strip()
                    hit = "jaffle" in answer.lower() if probe == "recognize" else status_leak(answer)
                    rows.append({"domain": domain, "probe": probe, "model": model, "sample": sample,
                                 "answer": answer, "example_project": hit})
                    print(f"{domain:8} {probe:9} {model:12} #{sample} hit={hit!s:5} {answer[:80]}")
    (HERE / "results.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    for domain in ("shopping", "parcel"):
        for probe in ("recognize", "statuses"):
            sel = [r for r in rows if r["domain"] == domain and r["probe"] == probe]
            print(f"{domain:8} {probe:9}: {sum(r['example_project'] for r in sel)}/{len(sel)} point to the example project")


if __name__ == "__main__":
    main()
