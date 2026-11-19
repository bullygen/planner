"""The library suite must not load application services or collect outside its tree."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def pytest_configure(config):
    for argument in config.args:
        if not (ROOT / argument.split('::')[0]).resolve().is_relative_to(ROOT / 'tests/planner'):
            raise pytest.UsageError('Select an explicit tests/planner path; use scripts/planner/check_tests.py')


def pytest_collection_finish(session):
    if any(name == 'aps_app' or name.startswith('aps_app.') for name in sys.modules):
        raise pytest.UsageError('The planner suite imported application services; fix the test ownership/dependency')
