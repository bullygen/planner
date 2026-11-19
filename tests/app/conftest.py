"""Application checks consume planner as an installed external dependency."""

from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def pytest_configure(config):
    for argument in config.args:
        if not (ROOT / argument.split('::')[0]).resolve().is_relative_to(ROOT / 'tests/app'):
            raise pytest.UsageError('Select an explicit tests/app path; use scripts/app/check_tests.py')
    import planner
    actual = Path(planner.__file__).resolve()
    try:
        installed = Path(metadata.distribution('asc-mission-planner').locate_file('planner/__init__.py')).resolve()
    except metadata.PackageNotFoundError as error:
        raise pytest.UsageError('App tests require an installed planner wheel; use scripts/app/check_tests.py') from error
    if actual != installed or actual.is_relative_to(ROOT / 'src'):
        raise pytest.UsageError('App tests must use the installed planner dependency, not checkout src/planner')
