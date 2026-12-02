"""The rules text states policy.yaml for each trigger: every name it defines, the resolutions and
edits that trigger permits, and the meaning rule of a review. The system prompt's example is a
reply the harness accepts, follows those rules, and names nothing from the evaluation project."""

import json
from pathlib import Path

import pytest

from dbtidy import policy, prompt, protocol, review
from dbtidy.tools import Registry, Tool

ROOT = Path(__file__).resolve().parents[1]
RULES = policy.load()
TRIGGERS = ["review", "audit"]
TOOLS = Registry([Tool("docs", "Documentation of a model.",
                       {"type": "object", "additionalProperties": False, "required": ["asset"],
                        "properties": {"asset": {"type": "string"}}}, lambda asset: "")])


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


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_evidence_is_cited_by_id_or_by_the_path_of_a_file_read(trigger):
    evidence = prompt.rules(trigger).split("## Evidence", 1)[1]
    assert "evidence IDs" in evidence and "paths of the project files you read" in evidence
    assert "a YAML file is documentation, a SQL file is code" in evidence


def test_the_task_names_what_is_under_review():
    assert prompt.task("review") == "A pull request is open against this dbt project. Review it."
    assert prompt.task("audit", ["a", "b"]) == "Audit these models of this dbt project: a, b."


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_the_system_prompt_holds_the_rules_the_tools_and_the_example(trigger):
    text = prompt.system(trigger, TOOLS)
    assert prompt.rules(trigger) in text and TOOLS.spec() in text
    assert json.dumps(prompt.example(trigger), indent=2) in text


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_the_example_is_a_reply_the_harness_accepts(trigger):
    parsed = protocol.parse(json.dumps(prompt.example(trigger), indent=2), TOOLS)
    assert isinstance(parsed, protocol.Final) and review.errors(parsed.review) == []


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_the_example_follows_the_rules_of_its_trigger(trigger):
    for finding in prompt.example(trigger)["review"]["findings"]:
        action = finding["action"]
        if action["kind"] == "fix":
            assert all(RULES["edits"][e["field"]][trigger] == "fix" for e in action["edits"])
        if action["kind"] == "ask":
            assert action["resolution"] in RULES["ask_resolution"][trigger][finding["issue"]]


def test_the_prompt_names_no_model_of_the_evaluation_project():
    models = {p.stem for p in (ROOT / "eval" / "fixture" / "models").rglob("*.sql")}
    text = prompt.system("review", TOOLS) + prompt.system("audit", TOOLS)
    assert models and not {m for m in models if m in text}
