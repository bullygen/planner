"""Standalone CLI options may only override the world when explicitly supplied."""

import ast

import pytest

from aps_app.projects.code.physical_sources import _loads_worlds


@pytest.mark.parametrize("signature, guard, valid", [
    ("**options", "options", True),
    ("*args, **options", "args or options", True),
    ("path=None, **options", "path is not None or options", True),
    ("path='x'", "path is not None", False),
    ("**options", "not options", False),
    ("**options", "external_override()", False),
    ("**options", "True", False),
])
def test_world_override_requires_explicit_options(signature, guard, valid):
    functions = ast.parse(f"""def make_project({signature}):
    if {guard}:
        return make_variant()
    return load_world_project(__file__, 'world.py')
""").body
    assert _loads_worlds(functions, ["world.py"], None) is valid
