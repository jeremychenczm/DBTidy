"""Raw tools show the project as its source files, and nothing outside it or from dbt's build.
SQL reads the built tables and nothing else, and dbt runs only commands that change nothing."""

import random

import duckdb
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


@pytest.fixture
def db(tmp_path):
    db = tmp_path / "parcels.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("create table parcels as select range as id, 'p' || range as code from range(250)")
    return db


def test_list_files_shows_the_source_files_only(project, db):
    ok, text = raw.tools(project, db).call("list_files", {})
    listed = text.splitlines()
    assert ok and {"dbt_project.yml", "models/marts/finance/fct_shipper_billing.sql"} <= set(listed)
    assert not [p for p in listed if p.startswith(("target/", "logs/")) or p == ".user.yml"]


def test_read_file_returns_a_listed_file(project, db):
    text = (project / "models/marts/finance/_finance.yml").read_text(encoding="utf-8")
    assert raw.tools(project, db).call("read_file", {"path": "models/marts/finance/_finance.yml"}) == (True, text)


def test_read_file_shows_at_most_500_lines(project, db):
    (project / "seeds" / "raw_scans.csv").write_text("".join(f"{i}\n" for i in range(600)), encoding="utf-8")
    ok, text = raw.tools(project, db).call("read_file", {"path": "seeds/raw_scans.csv"})
    assert ok and text.splitlines() == [str(i) for i in range(500)] + ["[showing the first 500 of 600 lines]"]


def test_read_file_refuses_anything_not_listed(project, db):
    tools = raw.tools(project, db)
    for path in ["../secret.txt", str(project.parent / "secret.txt"), "target/manifest.json", "models", "x.sql"]:
        ok, text = tools.call("read_file", {"path": path})
        assert not ok and text.startswith("ValueError: no file"), path


def test_only_a_review_can_read_the_diff(project, db):
    assert raw.tools(project, db, diff="diff --git a/x b/x").call("read_diff", {}) == (True, "diff --git a/x b/x")
    assert "read_diff" not in raw.tools(project, db).tools


def test_query_returns_csv(project, db):
    sql = "select id, code from parcels where id < 2 order by id"
    assert raw.tools(project, db).call("query", {"sql": sql}) == (True, "id,code\n0,p0\n1,p1\n")


def test_query_shows_at_most_200_rows(project, db):
    ok, text = raw.tools(project, db).call("query", {"sql": "select id from parcels"})
    lines = text.splitlines()
    assert ok and len(lines) == 1 + 200 + 1 and lines[-1] == "[showing the first 200 rows]"


@pytest.mark.parametrize("sql", ["insert into parcels values (999, 'p999')", "select * from read_csv('x.csv')",
                                 "copy parcels to 'out.csv'", "set enable_external_access = true"])
def test_query_cannot_write_or_touch_files(project, db, sql):
    ok, _ = raw.tools(project, db).call("query", {"sql": sql})
    assert not ok


def test_dbt_lists_the_project(project, db):
    generator = workspace.load_generator()
    generator.write(generator.generate(random.Random(generator.SEED)), project / "seeds")
    ok, text = raw.tools(project, db).call("dbt", {"command": "ls", "select": "stg_parcels+"})
    assert ok and "parcels.staging.stg_parcels" in text and "parcels.marts.finance.fct_shipper_billing" in text


@pytest.mark.parametrize("command", ["run", "build", "seed", "run-operation"])
def test_dbt_refuses_commands_that_write(project, db, command):
    assert raw.tools(project, db).check("dbt", {"command": command}) != []


def test_a_file_read_and_the_diff_are_cited_by_path(project, db):
    tools = raw.tools(project, db, diff="diff --git a/x b/x").tools
    assert tools["read_file"].evidence(path="./models/../dbt_project.yml") == {"kind": "file", "path": "dbt_project.yml"}
    assert tools["read_diff"].evidence() == {"kind": "file", "path": "pr.diff"}
    assert tools["query"].evidence is None and tools["dbt"].evidence is None
