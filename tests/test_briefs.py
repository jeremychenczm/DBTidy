"""A brief shows a change as the values that differ, under their dotted paths, and shows facts
without the entries that say nothing."""

from dbtidy.briefs import changes, compact


def test_changes_list_each_differing_value_under_its_path():
    base = {"a": {"filters": ["x > 0"], "measures": {"n": "COUNT(*)", "s": "SUM(x)"}}}
    head = {"a": {"filters": ["x > 1"], "measures": {"n": "COUNT(*)", "s": "SUM(y)"}}}
    assert changes(base, head) == {"a.filters": {"base": ["x > 0"], "head": ["x > 1"]},
                                   "a.measures.s": {"base": "SUM(x)", "head": "SUM(y)"}}
    assert changes(base, base) == {}


def test_a_key_only_one_side_has_is_one_change():
    assert changes({"old": {"sources": ["t"]}}, {"new": {"sources": ["t"]}}) == {
        "old": {"base": {"sources": ["t"]}, "head": None}, "new": {"base": None, "head": {"sources": ["t"]}}}


def test_compact_facts_drop_empty_entries_and_the_columns_of_ctes():
    facts = {"renamed": {"sources": ["t"], "filters": [], "measures": {}, "columns": ["id"]},
             "main": {"sources": ["renamed"], "filters": [], "columns": ["id"]}}
    assert compact(facts) == {"renamed": {"sources": ["t"]}, "main": {"sources": ["renamed"], "columns": ["id"]}}
