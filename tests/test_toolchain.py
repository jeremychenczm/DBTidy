"""Toolchain smoke test: dbt builds on DuckDB and compiles SQL that SQLGlot can parse."""

import os
import subprocess
from pathlib import Path

import duckdb
import sqlglot

SMOKE = Path(__file__).parent / "smoke"


def build(tmp_path):
    """Run dbt in its own process, as dbtidy will, so no connection outlives the build."""
    db = tmp_path / "smoke.duckdb"
    target = tmp_path / "target"
    result = subprocess.run(
        [
            "dbt", "build",
            "--project-dir", str(SMOKE),
            "--profiles-dir", str(SMOKE),
            "--target-path", str(target),
            "--log-path", str(tmp_path / "logs"),
        ],
        env={**os.environ, "DBTIDY_SMOKE_DB": str(db)},
        capture_output=True,
        text=True,
    )
    return result, db, target


def test_dbt_builds_and_compiles(tmp_path):
    result, db, target = build(tmp_path)
    assert result.returncode == 0, result.stdout[-2000:]

    with duckdb.connect(str(db), read_only=True) as con:
        rows = con.execute("select shipped_on::varchar, charges from daily_charges order by 1").fetchall()
    assert rows == [("2026-03-01", 100), ("2026-03-02", 25), ("2026-03-03", 80)]

    compiled = next(target.glob("compiled/**/daily_charges.sql")).read_text(encoding="utf-8")
    where = sqlglot.parse_one(compiled, read="duckdb").find(sqlglot.exp.Where)
    assert where.this.sql(dialect="duckdb") == "status IN ('delivered', 'returned')"
