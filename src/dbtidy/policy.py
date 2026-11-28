"""policy.yaml: the rules shared by the agent's prompt, the gate and the scorer."""

from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parents[2] / "policy.yaml"


def load(path=PATH):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
