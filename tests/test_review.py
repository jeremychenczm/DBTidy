"""The review format accepts every well-formed review and names exactly what is wrong otherwise."""

import copy

import pytest

from dbtidy import review

ASK = {"asset": "fct_shipper_billing", "issue": "logic_drift",
       "claim": "The PR bills lost shipments; the description says they are not billed.",
       "evidence": ["brief:9c1e22a0", "docs:41b7f310"],
       "action": {"kind": "ask", "resolution": "decide_intent", "question": "Should lost shipments be billed?",
                  "draft": {"field": "description", "value": "Bills every shipment, including lost ones."}}}
FIX = {"asset": "fct_lost_parcels", "issue": "missing_metadata", "claim": "The new model has no owner.",
       "evidence": ["docs:00aa11bb"],
       "action": {"kind": "fix", "edits": [{"asset": "fct_lost_parcels", "field": "owner", "value": "network-operations"},
                                           {"asset": "fct_lost_parcels", "field": "column:parcel_id", "value": "Parcel."}]}}
FLAG = {"asset": "stg_scans", "issue": "broken_claim", "claim": "scan_id is no longer unique.",
        "evidence": ["tests:5e5e5e5e"], "action": {"kind": "flag", "note": "Deduplication was removed."}}
VALID = {"summary": "Billing now includes lost shipments.", "findings": [ASK, FIX, FLAG]}


def with_change(change):
    bad = copy.deepcopy(VALID)
    change(bad)
    return bad


def test_well_formed_reviews_pass():
    assert review.errors(VALID) == []
    assert review.errors({"summary": "No documentation obligations.", "findings": []}) == []


@pytest.mark.parametrize("change,path,words", [
    (lambda r: r.pop("summary"), "review", "'summary' is a required property"),
    (lambda r: r["findings"].extend([FLAG] * 3), "review.findings", "is too long"),
    (lambda r: r["findings"][0].update(issue="wrong_type"), "review.findings[0].issue", "is not one of"),
    (lambda r: r["findings"][0].update(evidence=[]), "review.findings[0].evidence", "should be non-empty"),
    (lambda r: r["findings"][0].update(claim=""), "review.findings[0].claim", "should be non-empty"),
    (lambda r: r["findings"][0].update(severity="high"), "review.findings[0]", "'severity' was unexpected"),
    (lambda r: r["findings"][0]["action"].pop("resolution"), "review.findings[0].action", "'resolution' is a required"),
    (lambda r: r["findings"][0]["action"].update(resolution="approve"), "review.findings[0].action.resolution",
     "is not one of"),
    (lambda r: r["findings"][1]["action"].update(edits=[]), "review.findings[1].action.edits", "should be non-empty"),
    (lambda r: r["findings"][1]["action"]["edits"][0].update(field="sql"),
     "review.findings[1].action.edits[0].field", "does not match"),
    (lambda r: r["findings"][1]["action"]["edits"][0].update(field="column_description"),
     "review.findings[1].action.edits[0].field", "does not match"),
    (lambda r: r["findings"][2]["action"].update(edits=[]), "review.findings[2].action", "'edits' was unexpected"),
    (lambda r: r["findings"][2]["action"].update(kind="delete"), "review.findings[2].action.kind", "is not one of"),
])
def test_each_violation_is_reported_where_it_is(change, path, words):
    found = review.errors(with_change(change))
    assert any(line.startswith(f"{path}: ") and words in line for line in found), found
