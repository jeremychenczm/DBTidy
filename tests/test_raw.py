"""Raw tools show the project as its source files, and nothing outside it or from dbt's build."""

import pytest

from dbtidy import raw
from eval import workspace


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "project"
    workspace.copy_fixture(project)
    for path in ["target/manifest.json", "logs/dbt.log", ".user.yml"]:
        (project / path).parent.mkdir(exist_ok=True)
        (project / path).write_text("build output")
    (tmp_path / "secret.txt").write_text("outside the project")
    return project


def test_list_files_shows_the_source_files_only(project):
    ok, text = raw.tools(project).call("list_files", {})
    listed = text.splitlines()
    assert ok and {"dbt_project.yml", "models/marts/finance/fct_shipper_billing.sql"} <= set(listed)
    assert not [p for p in listed if p.startswith(("target/", "logs/")) or p == ".user.yml"]


def test_read_file_returns_a_listed_file(project):
    text = (project / "models/marts/finance/_finance.yml").read_text(encoding="utf-8")
    assert raw.tools(project).call("read_file", {"path": "models/marts/finance/_finance.yml"}) == (True, text)


def test_read_file_refuses_anything_not_listed(project):
    tools = raw.tools(project)
    for path in ["../secret.txt", str(project.parent / "secret.txt"), "target/manifest.json", "models", "x.sql"]:
        ok, text = tools.call("read_file", {"path": path})
        assert not ok and text.startswith("ValueError: no file"), path


def test_only_a_review_can_read_the_diff(project):
    assert raw.tools(project, diff="diff --git a/x b/x").call("read_diff", {}) == (True, "diff --git a/x b/x")
    assert "read_diff" not in raw.tools(project).tools
