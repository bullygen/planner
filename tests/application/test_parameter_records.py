"""Standalone physical records retain coverage and unknown values across JSON."""
import json
from datetime import date

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry


def laboratory_record(**changes):
    values = dict(parameter_id='receiver.power', label='Лабораторная мощность',
        quantity='power', unit='W', value=20., parameter_bounds=[10., 30.],
        source_kind='synthetic', calibration_status='not_calibrated',
        coverage=['receiver-a', 'receiver-b'], model_assumptions=['Заданные значения'],
        source_url_or_ref='declared-laboratory-input', retrieval_date=date.today().isoformat())
    values.update(changes)
    return ParameterRecord(**values)


def test_standalone_json_roundtrip_preserves_actual_configuration_coverage():
    original = laboratory_record()
    encoded = json.loads(json.dumps(original.to_dict()))
    restored = ParameterRecord.from_dict(encoded)
    assert restored == original
    assert restored.require_value('mW') == 20000.
    for identifier in original.coverage:
        registry = ParameterRegistry('lab', identifier, 1, (restored,))
        assert registry.get('receiver.power') == original
    encoded['coverage'].clear()
    encoded['model_assumptions'].append('changed elsewhere')
    assert restored.coverage == ('receiver-a', 'receiver-b')
    assert restored.model_assumptions == ('Заданные значения',)
    with pytest.raises(PlannerError, match='PARAMETER_PROFILE_MISMATCH'):
        ParameterRegistry('wrong-device', 'receiver-c', 1, (restored,))


def test_standalone_unknown_interval_stays_unknown_after_json_roundtrip():
    original = laboratory_record(value=None, unknown_reason='Точечное значение не выбрано')
    restored = ParameterRecord.from_dict(json.loads(json.dumps(original.to_dict())))
    assert restored.parameter_bounds == (10., 30.)
    with pytest.raises(PlannerError, match='PARAMETER_VALUE_UNKNOWN'):
        restored.require_value()


@pytest.mark.parametrize('invalid', [None, [], {}, {'coverage': []}])
def test_standalone_malformed_input_has_a_typed_error(invalid):
    with pytest.raises(PlannerError, match='PARAMETER_REGISTRY_INVALID'):
        ParameterRecord.from_dict(invalid)
