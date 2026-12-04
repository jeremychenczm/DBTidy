"""The ledger: one JSON line per model call, appended and never rewritten. It records what a
batch spent, so reopening a ledger restores what each run has paid and a stopped batch resumes
with its spend.

A row is written by the model client. The ledger reads three of its fields: run, cost (the
list-price cost of the reply) and hit (whether the reply came from the response cache, which
costs nothing).
"""

import json
from collections import defaultdict
from pathlib import Path


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.paid = defaultdict(float)  # run -> dollars actually spent
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                self.count(json.loads(line))

    def add(self, row):
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")
        self.count(row)

    def count(self, row):
        if not row["hit"]:
            self.paid[row["run"]] += row["cost"]

    def total(self):
        return sum(self.paid.values())
