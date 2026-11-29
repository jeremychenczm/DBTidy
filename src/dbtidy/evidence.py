"""The evidence a run observed. Every non-empty result of an evidence tool is recorded with what
it is about, so a finding's citations can be checked against what the run actually saw: the gate
and the scorer read this log, never the model's account of it.

An item is {"kind", "asset", "path"}, with None where it does not apply. Most items are cited by
an evidence ID, <kind>:<hash8>, hashed over the item and its content, so the same content always
gets the same ID. A file read with the raw tools is cited by its path instead, as Codex cites
the files it read.

Absolute paths, of the run's workspace and of the harness's working directory (where DuckDB
resolves relative paths), are replaced with /workspace before any text is recorded or reaches
the model.
"""

import hashlib
import json
import re
from pathlib import Path


class Log:
    def __init__(self, workspace):
        roots = {form for root in (Path(workspace).resolve(), Path.cwd()) for form in (str(root), root.as_posix())}
        # Longest first, so a root inside another one is replaced whole.
        self.roots = re.compile("|".join(map(re.escape, sorted(roots, key=len, reverse=True))), re.IGNORECASE)
        self.items = {}

    def redact(self, text):
        return self.roots.sub("/workspace", text)

    def add(self, kind, content, asset=None, path=None):
        """Record a result and return its evidence ID: None for a file, which is cited by its
        path, and for empty content, which is not evidence."""
        if not content.strip():
            return None
        item = {"kind": kind, "asset": asset, "path": path}
        if kind == "file":
            self.items[path] = item
            return None
        digest = hashlib.sha256(json.dumps([kind, asset, path, content]).encode()).hexdigest()[:8]
        self.items[f"{kind}:{digest}"] = item
        return f"{kind}:{digest}"
