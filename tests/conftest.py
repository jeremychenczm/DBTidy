"""Shared fixtures."""

import pytest

from eval import workspace


@pytest.fixture(scope="session")
def base(tmp_path_factory):
    """The fixture project, built once per session: (directory, dbt build's result). The directory
    holds project/, with its catalog.json written, and the database."""
    dest = tmp_path_factory.mktemp("base")
    return dest, workspace.build_base(dest)
