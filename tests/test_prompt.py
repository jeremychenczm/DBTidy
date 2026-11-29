"""The rules text states policy.yaml for each trigger: every name it defines, the resolutions and
edits that trigger permits, and the meaning rule of a review."""

import pytest

from dbtidy import policy, prompt

RULES = policy.load()
TRIGGERS = ["review", "audit"]


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_rules_name_every_issue_type_action_and_resolution(trigger):
    text = prompt.rules(trigger)
    assert RULES["triggers"][trigger] in text
    for name in [*RULES["issue_types"], *RULES["actions"], *RULES["resolutions"]]:
        assert f"- {name}: " in text


def test_each_trigger_recommends_its_own_resolutions():
    assert "- logic_drift: decide_intent" in prompt.rules("review")
    assert "- logic_drift: align_docs" in prompt.rules("audit")
    assert "- broken_claim: decide_intent or align_docs" in prompt.rules("audit")


@pytest.mark.parametrize("trigger,fix", [("review", {"owner", "carry_over"}), ("audit", {"owner", "grain"})])
def test_edits_are_split_by_what_the_trigger_permits(trigger, fix):
    fixable, proposed = prompt.rules(trigger).split("## Edits", 1)[1].split("may only propose", 1)
    assert {f for f in RULES["edits"] if f"- {f}: " in fixable} == fix
    assert {f for f in RULES["edits"] if f"- {f}: " in proposed} == set(RULES["edits"]) - fix
    assert all(RULES["edits"][f]["check"] in fixable for f in fix)


def test_only_a_review_forbids_changing_meaning_without_a_decision():
    assert "Do not change the documented meaning" in prompt.rules("review")
    assert "Do not change the documented meaning" not in prompt.rules("audit")
