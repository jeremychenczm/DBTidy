"""The gate's logic-changed models, found with dbt state comparison at run time, agree with the
set the episode generator computes from the project files."""

import shutil

import pytest

from dbtidy import project
from eval import episodes, workspace

CHANGES = {
    "variable": [{"file": "dbt_project.yml", "replace": "  dim_divisor: 139", "with": "  dim_divisor: 166"}],
    "macro": [{"file": "macros/billable_statuses.sql", "replace": "'in_transit', ", "with": ""}],
    "comment": [{"file": "models/staging/stg_rate_card.sql", "replace": "with source as (",
                 "with": "-- Published rates.\nwith source as ("}],
    "rename": [{"file": "models/marts/operations/dim_facilities.sql",
                "rename_to": "models/marts/operations/dim_sites.sql"}],
    "config": [{"file": "dbt_project.yml", "replace": "      +materialized: view\n    intermediate:",
                "with": "      +materialized: table\n    intermediate:"}],
}


@pytest.mark.parametrize("change", CHANGES)
def test_logic_changed_models_agree_with_the_generator(base, tmp_path, change):
    head = tmp_path / "project"
    shutil.copytree(base[0] / "project", head, ignore=shutil.ignore_patterns("target", "logs"))
    workspace.apply(head, CHANGES[change])
    found = project.logic_changed(head, tmp_path / workspace.DB, base[0] / "project")
    assert found and found == episodes.logic_changed(base[0] / "project", head)
