"""The evidence log records what a run saw, under IDs that depend only on content, and keeps
absolute paths away from the model; a finding's citations count only for what the log holds."""

from pathlib import Path

from dbtidy.evidence import Log, covers


def test_an_item_gets_an_id_from_its_kind_and_content(tmp_path):
    log = Log(tmp_path)
    found = log.add("docs", "Bills delivered shipments.", asset="fct_shipper_billing")
    assert found.startswith("docs:") and len(found) == len("docs:") + 8
    assert log.items == {found: {"kind": "docs", "asset": "fct_shipper_billing", "path": None}}


def test_the_same_content_gets_the_same_id_in_any_run(tmp_path):
    first, second = Log(tmp_path / "a"), Log(tmp_path / "b")
    assert first.add("sql", "select 1", asset="x") == second.add("sql", "select 1", asset="x")
    assert first.add("sql", "select 1", asset="x") != first.add("sql", "select 2", asset="x")
    assert first.add("sql", "select 1", asset="x") != first.add("sql", "select 1", asset="y")


def test_a_file_is_cited_by_its_path(tmp_path):
    log = Log(tmp_path)
    assert log.add("file", "version: 2", path="models/_finance.yml") is None
    assert log.items == {"models/_finance.yml": {"kind": "file", "asset": None, "path": "models/_finance.yml"}}


def test_empty_content_is_not_evidence(tmp_path):
    log = Log(tmp_path)
    assert log.add("query", " \n") is None and log.add("file", "", path="empty.yml") is None
    assert log.items == {}


def test_paths_of_the_workspace_and_working_directory_are_redacted(tmp_path):
    log = Log(tmp_path)
    text = (f"Performance info: {tmp_path / 'project' / 'target'}\n"
            f"Cannot access file \"{Path.cwd() / 'other.duckdb'}\"\n"
            f"{tmp_path.as_posix().upper()}/project")
    redacted = log.redact(text)
    assert redacted.startswith("Performance info: /workspace") and redacted.count("/workspace") == 3
    assert not [r for r in (tmp_path, Path.cwd()) if str(r).lower() in redacted.lower()
                or r.as_posix().lower() in redacted.lower()]


ITEMS = {"docs:1": {"kind": "docs", "asset": "a", "path": None},
         "docs:2": {"kind": "docs", "asset": "b", "path": None},
         "sql:1": {"kind": "sql", "asset": "a", "path": None},
         "models/_a.yml": {"kind": "file", "asset": None, "path": "models/_a.yml"},
         "models/a.sql": {"kind": "file", "asset": None, "path": "models/a.sql"}}


def test_drift_needs_a_doc_item_about_the_asset_and_a_code_or_data_item():
    assert covers(["docs:1", "sql:1"], ITEMS, ["a"], drift=True)
    assert not covers(["docs:2", "sql:1"], ITEMS, ["a"], drift=True)
    assert not covers(["docs:1", "sql:9"], ITEMS, ["a"], drift=True)
    assert not covers(["docs:1"], ITEMS, ["a"], drift=True)
    assert covers(["sql:1"], ITEMS, ["a"], drift=False)


def test_a_file_read_counts_by_its_type():
    assert covers(["models/_a.yml", "models/a.sql"], ITEMS, ["a"], drift=True)
    assert not covers(["models/a.sql", "sql:1"], ITEMS, ["a"], drift=True)
