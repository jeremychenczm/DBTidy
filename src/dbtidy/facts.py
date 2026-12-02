"""Facts extracted from a model's compiled SQL with SQLGlot: for each query scope (each CTE, and
"main" for the final select), what it reads, filters, joins and groups on, what it computes, and
which columns it outputs.

The SQL is qualified first, with the column types from catalog.json, so every column names the
relation it comes from and `select *` is expanded to the columns it stands for. Two queries that
differ only in such shorthand then have the same facts.

The measures are the computed columns, every output that does not pass a column through, each
with its full expression, except that the inside of a CASE or COALESCE is folded to case(...) or
coalesce(...). The facts summarise a model; a mapping is read from its SQL.
"""

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify

FOLDED = {exp.Case: "case(...)", exp.Coalesce: "coalesce(...)"}


def facts(sql, columns):
    """{scope: {"sources", "filters", "joins", "grouping", "measures", "columns"}} for compiled SQL,
    given the column types of the relations it reads (project.columns)."""
    tree = qualify(sqlglot.parse_one(sql, read="duckdb"), schema=columns, dialect="duckdb", quote_identifiers=False)
    return {**{cte.alias: scope(cte.this) for cte in tree.ctes}, "main": scope(tree)}


def keys(sql, columns):
    """The output columns a model's rows are grouped by, or None when its SQL does not show them.
    They are traced down from the final select, through selects that read one CTE and pass its
    columns on, to the GROUP BY that makes the rows; every grouping expression must reach the
    output as a column."""
    tree = qualify(sqlglot.parse_one(sql, read="duckdb"), schema=columns, dialect="duckdb", quote_identifiers=False)
    ctes = {cte.alias: cte.this for cte in tree.ctes}
    select, output = tree, {e.alias_or_name: e.alias_or_name for e in tree.expressions}  # column here: its output name
    while isinstance(select, exp.Select) and not select.args.get("group"):
        source = select.args["from_"].this
        if select.args.get("joins") or not isinstance(source, exp.Table) or source.name not in ctes:
            return None
        output = {e.unalias().name: output[e.alias_or_name] for e in select.expressions
                  if isinstance(e.unalias(), exp.Column) and e.alias_or_name in output}
        select = ctes[source.name]
    if not isinstance(select, exp.Select):
        return None
    projected = {e.unalias(): e.alias_or_name for e in select.expressions}
    names = [output.get(projected.get(g)) for g in select.args["group"].expressions]
    return None if None in names else names


def scope(select):
    joins = select.args.get("joins") or []
    where, group = select.args.get("where"), select.args.get("group")
    return {
        "sources": [source(t) for t in [select.args["from_"].this, *(j.this for j in joins)]],
        "filters": [render(where.this)] if where else [],
        "joins": [{"type": j.side or j.kind or "INNER", "source": source(j.this), "on": render(j.args["on"])}
                  for j in joins],
        "grouping": [render(e) for e in group.expressions] if group else [],
        "measures": {e.alias: folded(e.this) for e in select.expressions if not isinstance(e.unalias(), exp.Column)},
        "columns": [e.alias_or_name for e in select.expressions],
    }


def source(table):
    return table.name if table.alias == table.name else f"{table.name} AS {table.alias}"


def folded(expression):
    return render(expression.transform(lambda node: exp.var(FOLDED[type(node)]) if type(node) in FOLDED else node))


def render(expression):
    return expression.sql(dialect="duckdb")
