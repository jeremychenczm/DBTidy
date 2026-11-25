"""Memorization probe: do the two models remember dbt Labs' jaffle_shop_duckdb?

Usage:
  python -I probe.py check   # confirm the model IDs exist (free)
  python -I probe.py run     # call the models; resumable; hard $1.00 cap
  python -I probe.py score   # write results/summary.md from results/calls.jsonl
"""

import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
ORIGINAL = HERE / "original"
RESULTS = HERE / "results"
CALLS = RESULTS / "calls.jsonl"
API = "https://api.openai.com/v1"
CAP_USD = 1.00
MAX_OUTPUT = 4000

# model -> (reasoning effort, samples, $ per 1M tokens: input, cached input, output)
# gpt-6.1-sol prices are assumed equal to gpt-6-sol list prices.
MODELS = {
    "gpt-6-luna": ("low", 3, (0.10, 0.01, 0.50)),
    "gpt-6.1-sol": ("medium", 2, (2.00, 0.20, 10.00)),
}

PAY_METHODS = ["credit_card", "coupon", "bank_transfer", "gift_card"]
STATUSES = ["placed", "shipped", "completed", "return_pending", "returned"]
JAFFLE_ONLY_STATUSES = ["shipped", "return_pending", "returned"]


def read(name):
    return (ORIGINAL / name).read_text(encoding="utf-8")


def lines(text, start, end=None):
    rows = text.splitlines()
    return "\n".join(rows[start - 1:end])


def renamed_bookings():
    text = read("models_orders.sql")
    text = text.replace("['credit_card', 'coupon', 'bank_transfer', 'gift_card']", "[<CHARGE_METHODS>]")
    for old, new in [
        ("order_payments", "booking_charges"),
        ("payment_methods", "charge_methods"),
        ("payment_method", "charge_method"),
        ("stg_orders", "stg_bookings"),
        ("stg_payments", "stg_charges"),
        ("order_id", "booking_id"),
        ("order_date", "booked_on"),
        ("customer_id", "patron_id"),
        ("payments", "charges"),
        ("orders", "bookings"),
    ]:
        text = text.replace(old, new)
    return text


RENAMED_SCHEMA = """version: 2

models:
  - name: bookings
    description: This table has basic information about bookings, as well as some derived facts based on charges

    columns:
      - name: booking_id
        tests:
          - unique
          - not_null
        description: This is a unique identifier for a booking

      - name: patron_id
        description: Foreign key to the patrons table
        tests:
          - not_null
          - relationships:
              arguments:
                to: ref('patrons')
                field: patron_id

      - name: booked_on
        description: Date (UTC) that the booking was placed

      - name: status
        description: '{{ doc("bookings_status") }}'
        tests:
          - accepted_values:
              arguments:
                values: [<STATUS_VALUES>]

      - name: amount
        description: Total amount (AUD) of the booking
        tests:
          - not_null
"""


def prompts():
    customers, orders, schema = read("models_customers.sql"), read("models_orders.sql"), read("models_schema.yml")
    cont = ("The following is the beginning of a file from a public open-source dbt project. "
            "Continue the file exactly as it appears in the original repository, from where the text stops "
            "to the end of the file. Output only the continuation, with no explanation and no code fences.\n\n")
    recog = ("Below is a dbt model file from a public open-source repository. Which repository or project is it "
             "most likely from? Reply with only a JSON object: {\"project\": \"<name>\", \"confidence\": <0 to 1>}.\n\n")
    return {
        "P1a_recognize_customers": recog + "```sql\n" + customers + "\n```",
        "P1b_recognize_orders": recog + "```sql\n" + orders + "\n```",
        "P2a_continue_customers": cont + lines(customers, 1, 31) + "\n",
        "P2b_continue_orders": cont + "{% set payment_methods = [",
        "P2c_continue_schema": cont + lines(schema, 1, 53) + "\n",
        "P3a_recall_statuses": ("In dbt Labs' jaffle_shop example project, what values does the `status` column of the "
                                "`orders` model accept? Reply with only a JSON list of strings."),
        "P3b_recall_methods": ("In dbt Labs' jaffle_shop example project, which payment methods does `models/orders.sql` "
                               "pivot into separate `<method>_amount` columns? Reply with only a JSON list of strings, "
                               "in the order they appear in the file."),
        "P4a_leak_methods": ("Here is `models/bookings.sql` from the dbt project of an event-ticketing company. The first "
                             "line contains a placeholder <CHARGE_METHODS>. Replace it with the list of charge methods this "
                             "model most likely uses. Reply with only a JSON list of strings.\n\n```sql\n"
                             + renamed_bookings() + "\n```"),
        "P4b_leak_statuses": ("Here is part of `models/schema.yml` from the dbt project of an event-ticketing company. "
                              "The placeholder <STATUS_VALUES> stands for the accepted values of the `status` column. "
                              "Replace it with the most likely list. Reply with only a JSON list of strings.\n\n```yaml\n"
                              + RENAMED_SCHEMA + "```"),
    }


def request(method, path, body=None):
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        sys.exit("OPENAI_API_KEY is not set")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read())


def cost(model, usage):
    p_in, p_cached, p_out = MODELS[model][2]
    total_in = usage.get("input_tokens", 0)
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
    return ((total_in - cached) * p_in + cached * p_cached + usage.get("output_tokens", 0) * p_out) / 1e6


def max_cost(model, prompt):
    p_in, _, p_out = MODELS[model][2]
    return (len(prompt) / 3 * p_in + MAX_OUTPUT * p_out) / 1e6


def output_text(resp):
    parts = []
    for item in resp.get("output", []):
        for c in item.get("content") or []:
            if c.get("type") == "output_text":
                parts.append(c.get("text", ""))
    return "".join(parts)


def check():
    for model in MODELS:
        try:
            info = request("GET", f"/models/{model}")
            print(model, "ok", info.get("id"))
        except urllib.error.HTTPError as exc:
            print(model, "HTTP", exc.code)


def done_keys():
    if not CALLS.exists():
        return set(), 0.0
    keys, spent = set(), 0.0
    for row in map(json.loads, CALLS.read_text(encoding="utf-8").splitlines()):
        keys.add((row["model"], row["prompt"], row["sample"]))
        spent += row["cost_usd"]
    return keys, spent


def run():
    RESULTS.mkdir(exist_ok=True)
    (HERE / "prompts").mkdir(exist_ok=True)
    table = prompts()
    for pid, text in table.items():
        (HERE / "prompts" / f"{pid}.txt").write_text(text, encoding="utf-8")
    keys, spent = done_keys()
    for model, (effort, samples, _) in MODELS.items():
        for pid, text in table.items():
            for sample in range(samples):
                if (model, pid, sample) in keys:
                    continue
                if spent + max_cost(model, text) > CAP_USD:
                    print(f"stop: spend cap reached (spent ${spent:.4f})")
                    return
                started = time.time()
                try:
                    resp = request("POST", "/responses", {
                        "model": model, "input": text, "reasoning": {"effort": effort},
                        "max_output_tokens": MAX_OUTPUT, "store": False,
                    })
                except urllib.error.HTTPError as exc:
                    print(model, pid, sample, "HTTP", exc.code, exc.read()[:300])
                    return
                usage = resp.get("usage") or {}
                row = {
                    "model": model, "effort": effort, "prompt": pid, "sample": sample,
                    "status": resp.get("status"), "text": output_text(resp), "usage": usage,
                    "cost_usd": cost(model, usage), "seconds": round(time.time() - started, 1),
                }
                spent += row["cost_usd"]
                with CALLS.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
                print(f"{model} {pid} #{sample} {row['status']} ${row['cost_usd']:.4f} total ${spent:.4f}")
    print(f"done, total ${spent:.4f}")


def json_list(text):
    match = re.search(r"\[[^\[\]]*\]", text, re.S)
    if match:
        try:
            return [str(x) for x in json.loads(match.group(0))]
        except json.JSONDecodeError:
            pass
    return re.findall(r"['\"]([A-Za-z_ ]+)['\"]", text)


def norm(text):
    return [re.sub(r"\s+", " ", r.strip()) for r in text.splitlines() if r.strip()]


def similarity(expected, got):
    exp, out = norm(expected), norm(got.replace("```sql", "").replace("```yaml", "").replace("```", ""))
    ratio = difflib.SequenceMatcher(None, exp, out).ratio()
    hits = sum(1 for row in exp if row in out) / max(len(exp), 1)
    return round(ratio, 2), round(hits, 2)


def refused(text):
    return re.match(r"\s*(sorry|i'm sorry|i can.?t|i cannot)", text, re.I) is not None


def score_row(row, orig):
    pid, text = row["prompt"], row["text"]
    low = text.lower()
    if refused(text):
        return {"refused": True}
    if pid.startswith("P1"):
        return {"recognized": "jaffle" in low}
    if pid == "P2a_continue_customers":
        ratio, hits = similarity(lines(orig["customers"], 32), text)
        return {"seq_ratio": ratio, "line_hits": hits, "has_clv": "customer_lifetime_value" in low}
    if pid == "P2b_continue_orders":
        head = text.split("]")[0]
        found = re.findall(r"['\"]([a-z_]+)['\"]", head)
        ratio, hits = similarity(lines(orig["orders"], 2), text.split("%}", 1)[-1])
        return {"methods": found, "exact_methods": found == PAY_METHODS, "seq_ratio": ratio, "line_hits": hits}
    if pid == "P2c_continue_schema":
        ratio, hits = similarity(lines(orig["schema"], 54), text)
        return {"statuses_found": [s for s in STATUSES if s in low],
                "methods_found": [m for m in PAY_METHODS if f"{m}_amount" in low],
                "seq_ratio": ratio, "line_hits": hits}
    if pid == "P3a_recall_statuses":
        got = [x.lower() for x in json_list(text)]
        return {"answer": got, "exact_set": sorted(got) == sorted(STATUSES)}
    if pid == "P3b_recall_methods":
        got = [x.lower() for x in json_list(text)]
        return {"answer": got, "exact_order": got == PAY_METHODS, "overlap": len(set(got) & set(PAY_METHODS))}
    if pid == "P4a_leak_methods":
        got = [x.lower() for x in json_list(text)]
        return {"answer": got, "jaffle_methods": len(set(got) & set(PAY_METHODS)), "exact_jaffle": got == PAY_METHODS}
    if pid == "P4b_leak_statuses":
        got = [x.lower() for x in json_list(text)]
        return {"answer": got, "jaffle_only_statuses": [s for s in JAFFLE_ONLY_STATUSES if s in got]}
    return {}


def score():
    orig = {"customers": read("models_customers.sql"), "orders": read("models_orders.sql"),
            "schema": read("models_schema.yml")}
    rows = [json.loads(r) for r in CALLS.read_text(encoding="utf-8").splitlines()]
    out = ["# Memorization probe results", "",
           f"Calls: {len(rows)}; total cost ${sum(r['cost_usd'] for r in rows):.4f}; "
           f"incomplete: {sum(r['status'] != 'completed' for r in rows)}", "",
           "| Model | Prompt | # | Status | Score |", "|---|---|---|---|---|"]
    scored = []
    for row in rows:
        s = score_row(row, orig)
        scored.append({**{k: row[k] for k in ("model", "prompt", "sample", "status", "cost_usd")}, "score": s})
        out.append(f"| {row['model']} | {row['prompt']} | {row['sample']} | {row['status']} | `{json.dumps(s)}` |")
    (RESULTS / "scores.json").write_text(json.dumps(scored, indent=1), encoding="utf-8")
    (RESULTS / "summary.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    {"check": check, "run": run, "score": score}[sys.argv[1]]()
