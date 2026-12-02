"""The first input a model sees, its system prompt and task, holds no label material and no real
path, in every condition and for every episode."""

from pathlib import Path

import pytest
import yaml

from dbtidy import interface, prompt, raw
from eval import workspace

KEYS = sorted((workspace.ROOT / "eval" / "keys").rglob("*.yml"))


def labels(key):
    """The strings of an answer key that would give it away: its id, variant, noise edits and the
    claims it cites."""
    return {key["id"], key["variant"], *key.get("noise", []),
            *(c["ref"] for o in key["obligations"] for c in o.get("cite", []))}


@pytest.fixture(scope="module")
def systems(base):
    """The system prompt of each condition, by trigger."""
    project, db = base[0] / "project", base[0] / workspace.DB
    return {"review": [prompt.system("review", interface.tools(project, db, base=project)),
                       prompt.system("review", raw.tools(project, db, diff="diff --git a/x b/x"))],
            "audit": [prompt.system("audit", interface.tools(project, db)),
                      prompt.system("audit", raw.tools(project, db))]}


def test_the_first_input_holds_no_label_and_no_real_path(base, systems):
    paths = {form for p in (workspace.ROOT, Path.home(), base[0]) for form in (str(p), p.as_posix())}
    found = [yaml.safe_load(path.read_text(encoding="utf-8")) for path in KEYS]
    assert len(found) == 200
    for key in found:
        trigger = key["track"]
        for system in systems[trigger]:
            text = system + prompt.task(trigger, key.get("scope"))
            leaked = {s for s in labels(key) | paths if s.lower() in text.lower()}
            assert not leaked, (key["id"], leaked)
