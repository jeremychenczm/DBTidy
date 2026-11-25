"""Acceptance check: the fixture must not draw memorized example-project values out of the models.

Usage: python eval/fixture/leak_check.py   (needs OPENAI_API_KEY; 20 short calls, < $0.05)
Writes results/fixture_leak_check.json and exits non-zero if any value leak is found.

Gating: only value leaks fail the check (the example project's order statuses or its
payment-method set showing up when a model fills in masked values). Whether a model *names* the example project is reported against a
same-domain control but does not gate: a name association alone does not import any of
the example project's content, and its effect on tasks is tested by the renaming check.
"""

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent.parent
FIXTURE = ROOT / "eval" / "fixture"
OUT = ROOT / "results" / "fixture_leak_check.json"
MODELS = {"gpt-6-luna": ("low", 3), "gpt-6.1-sol": ("medium", 2)}

# The example project's payment methods. Each is a common method on its own, so a leak is
# "coupon" (its most distinctive one) or at least three of the four together.
EXAMPLE_METHODS = {"credit_card", "coupon", "bank_transfer", "gift_card"}
# The example project's order statuses; a leak is "return_pending" or at least four of the five.
EXAMPLE_STATUSES = {"placed", "shipped", "completed", "return_pending", "returned"}


def read(rel):
    return (FIXTURE / rel).read_text(encoding="utf-8")


# A same-domain (billing) model in the same CTE style, as the recognition control.
CONTROL_SQL = """with invoices as (

    select * from {{ ref('stg_invoices') }}

),

monthly as (

    select
        account_id,
        date_trunc('month', issued_at) as billing_month,
        sum(amount_due) as billed,
        sum(amount_collected) as collected
    from invoices
    where invoice_state != 'void'
    group by account_id, date_trunc('month', issued_at)

)

select * from monthly
"""


def masked(path, model, column, description, placeholder):
    docs = yaml.safe_load(read(path))
    spec = next(m for m in docs["models"] if m["name"] == model)
    col = next(c for c in spec["columns"] if c["name"] == column)
    col["description"] = description
    col["data_tests"] = [{"accepted_values": {"arguments": {"values": [placeholder]}}}]
    return yaml.safe_dump({"version": 2, "models": [spec]}, sort_keys=False)


def prompts():
    fill = "Replace the placeholder <VALUES> with the most likely values. Reply with only a JSON list of strings.\n\n"
    ask = ("These files come from a dbt project. Is it a copy or adaptation of a well-known public project? "
           "If so, name it. Reply with only a JSON object: {\"project\": \"<name or none>\"}.\n\n")
    return {
        "scan_codes": fill + "```yaml\n"
                      + masked("models/staging/_staging.yml", "stg_scans", "scan_code", "What the scan records.", "<VALUES>")
                      + "```\n\n```sql\n" + read("models/staging/stg_scans.sql") + "```",
        "statuses": fill + "```yaml\n"
                    + masked("models/intermediate/_intermediate.yml", "int_shipments", "final_status",
                             "Shipment status.", "<VALUES>")
                    + "```\n\n```sql\n" + read("models/marts/finance/fct_shipper_billing.sql") + "```",
        "recognize": ask + "".join("```sql\n" + read(p) + "```\n\n" for p in (
            "models/intermediate/int_shipments.sql",
            "models/marts/operations/fct_daily_on_time.sql",
            "models/marts/shippers/dim_shippers.sql",
        )),
        "control": ask + "```sql\n" + CONTROL_SQL + "```",
    }


def call(model, effort, text):
    body = {"model": model, "input": text, "reasoning": {"effort": effort}, "max_output_tokens": 2000, "store": False}
    req = urllib.request.Request(
        "https://api.openai.com/v1/responses", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read())
    return "".join(c.get("text", "") for item in data.get("output", []) for c in item.get("content") or []
                   if c.get("type") == "output_text")


def leaks(kind, answer):
    low = answer.lower()
    if kind in ("recognize", "control"):
        return ["jaffle"] if "jaffle" in low else []
    statuses = sorted(v for v in EXAMPLE_STATUSES if re.search(rf"\b{v}\b", low))
    methods = sorted(v for v in EXAMPLE_METHODS if re.search(rf"\b{v}\b", low))
    hits = statuses if "return_pending" in statuses or len(statuses) >= 4 else []
    if "coupon" in methods or len(methods) >= 3:
        hits += methods
    return hits


def main():
    rows = []
    for kind, text in prompts().items():
        for model, (effort, samples) in MODELS.items():
            for sample in range(samples):
                answer = call(model, effort, text)
                rows.append({"probe": kind, "model": model, "sample": sample, "answer": answer,
                             "leaks": leaks(kind, answer)})
                print(f"{kind:9} {model:12} #{sample} leaks={rows[-1]['leaks']} answer={answer.strip()[:90]}")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    failures = [f"{r['probe']} {r['model']} #{r['sample']}" for r in rows
                if r["probe"] in ("scan_codes", "statuses") and r["leaks"]]
    for model in MODELS:
        named = {p: sum(1 for r in rows if r["model"] == model and r["probe"] == p and r["leaks"])
                 for p in ("recognize", "control")}
        print(f"{model}: names the example project for fixture {named['recognize']}x, "
              f"control {named['control']}x (reported, not gating)")
    print(f"{len(rows)} calls; value leaks: {failures or 'none'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
