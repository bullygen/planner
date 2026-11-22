"""Проверка редактирования секций в открытом примере S08."""

from copy import deepcopy
from pathlib import Path
import runpy

import pytest


TUTORIAL = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/17_sunshade_geometry.py'


def test_right_section_can_rotate_independently():
    program = runpy.run_path(str(TUTORIAL))
    original = program['soap_configuration']()['geometry']['polygons']
    before = deepcopy(original)
    geometry = program['trial_geometry'](original, 3.5)
    left, right, *other = geometry['parameters']
    right['normal'][:] = [0., 0., 1.]
    other[0]['position'][0] += 1.
    assert left['normal'] == before['parameters'][0]['normal']
    assert right['position'][1] == 3.5
    assert original == before
    with pytest.raises(ValueError, match='выходит за раму'):
        program['trial_geometry'](original, 5.)
