"""The model client. A Model is a callable that takes the harness's message list and returns the
reply text, as the scripted fake does in the tests. Requests go to the OpenAI Responses API.

Every reply is cached under a hash of the request and the sample number, so a rerun is free and
gets the same replies. The sample number keeps the samples of one episode independent: their
first requests are identical, and without it the second sample would replay the first.

Every call, cached or not, writes a ledger row with the reply's tokens, list-price cost and
latency. A cache hit repeats the original reply's cost and latency, so cost and time can be read
for any run, but the ledger counts it as paying nothing. Only a call that is not cached is
checked against the spend caps, so a batch at its cap can still replay what it has run.
"""

import hashlib
import json
import time
from pathlib import Path

import openai

# Dollars per million tokens, Standard tier: input, cached input, cache write (at the default
# 30-minute lifetime) and output, which includes reasoning tokens.
PRICES = {
    "gpt-6-luna": (0.10, 0.01, 0.125, 0.50),
    "gpt-6.1-sol": (2.00, 0.10, 2.50, 10.00),
}


def cost(model, usage):
    """The list-price cost in dollars of a reply's usage. Each input token is billed once, at the
    rate for uncached, cached or written to the cache."""
    fresh, read, write, output = PRICES[model]
    uncached = usage["input"] - usage["cached"] - usage["written"]
    return (uncached * fresh + usage["cached"] * read + usage["written"] * write + usage["output"] * output) / 1e6


class Model:
    def __init__(self, name, effort, ledger, cache, run, condition, sample=0, client=None):
        self.name, self.effort, self.sample = name, effort, sample
        self.ledger, self.cache = ledger, Path(cache)
        self.run, self.condition = run, condition
        self.client = client or openai.OpenAI()
        self.cache.mkdir(parents=True, exist_ok=True)
        self.rows = []  # this model's ledger rows, for the run record

    def __call__(self, messages):
        request = {"model": self.name, "reasoning": {"effort": self.effort}, "input": messages}
        key = hashlib.sha256(json.dumps([request, self.sample], sort_keys=True).encode()).hexdigest()
        path = self.cache / f"{key}.json"
        hit = path.exists()
        if hit:
            reply = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.ledger.check(self.run)
            reply = self.send(request)
            path.write_text(json.dumps(reply), encoding="utf-8")
        row = {"run": self.run, "condition": self.condition, "model": self.name, "effort": self.effort,
               "sample": self.sample, "key": key, "hit": hit, "status": reply["status"], **reply["usage"],
               "cost": cost(self.name, reply["usage"]), "latency": reply["latency"]}
        self.ledger.add(row)
        self.rows.append(row)
        return reply["text"]

    def send(self, request):
        """Call the API and return the reply as it is cached: text, status, latency and usage."""
        start = time.monotonic()
        response = self.client.responses.create(**request, store=False)
        usage = response.usage
        return {"text": response.output_text, "status": response.status,
                "latency": round(time.monotonic() - start, 3),
                "usage": {"input": usage.input_tokens,
                          "cached": usage.input_tokens_details.cached_tokens,
                          "written": usage.input_tokens_details.cache_write_tokens,
                          "output": usage.output_tokens,
                          "reasoning": usage.output_tokens_details.reasoning_tokens}}
