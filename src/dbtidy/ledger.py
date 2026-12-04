"""The ledger: one JSON line per model call, appended and never rewritten. It records what a
batch spent, so reopening a ledger restores what each run has paid and a stopped batch resumes
with its spend.

A row is written by the model client. The ledger reads three of its fields: run, cost (the
list-price cost of the reply) and hit (whether the reply came from the response cache, which
costs nothing).

A ledger also holds the spend caps of its batch and of each run in it. Before a paid call the
client asks the ledger to check them: a call is refused once its run or the batch has paid its
cap, so spend can pass a cap by at most the cost of one call.
"""

import json
from collections import defaultdict
from pathlib import Path


class SpendCap(Exception):
    """A paid call refused because its run or the batch has reached its cap."""


class Ledger:
    def __init__(self, path, batch_cap, run_cap):
        self.path = Path(path)
        self.batch_cap, self.run_cap = batch_cap, run_cap  # dollars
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

    def check(self, run):
        if self.paid[run] >= self.run_cap:
            raise SpendCap(f"run {run} has paid ${self.paid[run]:.4f} of its ${self.run_cap} cap")
        if self.total() >= self.batch_cap:
            raise SpendCap(f"the batch has paid ${self.total():.4f} of its ${self.batch_cap} cap")
