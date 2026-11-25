"""Facts extracted from compiled SQL with SQLGlot."""

import sqlglot
from sqlglot import exp


def filters(sql):
    """Map each query scope (a CTE name, or "main") to its WHERE predicates."""
    tree = sqlglot.parse_one(sql, read="duckdb")
    found = {}
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if where is None:
            continue
        cte = select.find_ancestor(exp.CTE)
        scope = cte.alias if cte else "main"
        found.setdefault(scope, []).append(where.this.sql(dialect="duckdb"))
    return found
