"""Check that the gate's logic-changed models agree with every review key's.

The gate finds them at run time with dbt state comparison (dbtidy.project.logic_changed); the
generator wrote them into the keys from the project files. Each head is the base project with
the episode's edits applied, unbuilt, since dbt ls parses the project itself.

Run: python -m eval.check_logic_changed
"""

import shutil
import tempfile
from pathlib import Path

import yaml

from dbtidy.project import logic_changed
from eval import workspace

EPISODES = workspace.ROOT / "eval" / "episodes" / "review"
KEYS = workspace.ROOT / "eval" / "keys" / "review"


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def main():
    base = workspace.cached_base()
    keys = sorted(KEYS.glob("*.yml"))
    disagree = 0
    for path in keys:
        key, spec = load(path), load(EPISODES / path.name)
        with tempfile.TemporaryDirectory(dir=workspace.RUNS) as tmp:
            head = Path(tmp) / "project"
            shutil.copytree(base / "project", head, ignore=shutil.ignore_patterns("target", "logs"))
            workspace.apply(head, spec["edits"])
            found = set(logic_changed(head, Path(tmp) / workspace.DB, base / "project"))
        expected = set(key["logic_changed"])
        if found != expected:
            disagree += 1
            print(f"{key['id']}: gate only {sorted(found - expected)}, key only {sorted(expected - found)}", flush=True)
    print(f"{len(keys) - disagree} of {len(keys)} review episodes agree")


if __name__ == "__main__":
    main()
