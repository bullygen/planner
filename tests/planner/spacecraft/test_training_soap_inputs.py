"""Training §13: паспорт SOAP JSON и явные параметры, без native расчёта."""

from copy import deepcopy
import math
from types import SimpleNamespace as NS

import pytest
from soap_adapter.payload import prepare_payload, validate_payload

from tests.planner.training.graph_transformer.data.test_dataset_manifest import FixtureTrainingDomain
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory

from planner.plugins.training.core.storage import publish_json
from planner.plugins.training.graph_transformer.data.instance_contract import (
    read_instance,
    restore_intent,
)
from planner.plugins.training.graph_transformer.environment.adapters import SpacecraftTrainingDomain
from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter, SoapSimulator
from planner.ports.simulator import SimulationStatus, SimulatorRequest
from tests.planner.spacecraft.soap.test_soap_execution_contract import payload


@pytest.mark.parametrize('field,value', [
    ('dump_speed', None), ('dump_speed', True), ('dump_speed', '1'),
    ('dump_speed', 0), ('dump_speed', -1.), ('dump_speed', float('nan')), ('dump_speed', float('inf')),
    # SOAP can substitute dump_speed for a zero acc_speed. Both fields must reject zero.
    ('acc_speed', 0),
])
def test_wheel_rates_require_explicit_positive_finite_json_numbers(field, value):
    source = payload()
    source['control_systems']['reaction_wheels']['parameters'][0][field] = value
    issues = validate_payload(source)
    assert any(issue.code == '1461_reaction_wheels.parameters' and field in issue.message for issue in issues)


@pytest.mark.parametrize('operation', ['validate', 'propagate'])
@pytest.mark.parametrize('field', ['dump_speed', 'acc_speed'])
def test_missing_hardware_parameter_is_rejected_before_install_or_execution(tmp_path, field, operation):
    source = payload()
    del source['control_systems']['reaction_wheels']['parameters'][0][field]
    original = deepcopy(source)
    def forbidden(*args, **kwargs):
        pytest.fail('Invalid input must not install or launch SOAP')
    simulator = SoapSimulator(root=tmp_path/'soap', lifecycle=NS(status=lambda: {}, ensure_ready=forbidden), data_root=(tmp_path/'soap') / 'data')
    result = SoapAdapter(simulator).run(SimulatorRequest(simulator='soap', operation=operation, payload=source))
    assert result.status == SimulationStatus.INPUT_INVALID and not result.ok
    assert any(issue.code == '1744_SOAP_NATIVE_1461_REACTION_WHEELS_PARAMETERS'
               and issue.source_code == '1461_reaction_wheels.parameters' and field in issue.message for issue in result.issues)
    assert source == original
    prepared, _ = prepare_payload(source, source_dir=tmp_path, run_dir=tmp_path/'run', files_dir=tmp_path/'files')
    assert prepared['control_systems'] == source['control_systems']


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_full_soap_input_survives_instance_cas_and_adapter_preparation(input_factory, monkeypatch, tmp_path, scenario):
    planner, make = input_factory
    source = payload()
    wheel = source['control_systems']['reaction_wheels']['parameters'][0]
    wheel.update(initial_speed=[1., -2., 3., -4.], dump_speed=.31, acc_speed=.47)
    source['control_systems']['pulse_engines'] = {'count': 1, 'parameters': [{
        'position': [1., 0., 0.], 'effective_exhaust_velocity_body_m_s': [0., 2000., 0.],
        'propellant_mass_kg': 2., 'max_thrust_n': 1.}]}
    assert validate_payload(source) == ()
    # Признаки буквально заданы: не рассчитываем реальный spacecraft graph,
    # физику, маски или орбиту. Проверяется канонический instance и bindings.
    monkeypatch.setattr(SpacecraftTrainingDomain, 'build_graph', FixtureTrainingDomain.build_graph)
    intent, record = make(scenario, config={'soap_payload': source})
    original = deepcopy(intent.to_dict())
    saved = read_instance(planner, publish_json(planner, 'training-instance', record))
    restored = restore_intent(saved)
    assert restored.to_dict() == original
    assert saved['environment']['configuration']['soap_payload'] == source
    assert saved['initial_state']['spacecraft'] == {key: source['spacecraft'][key] for key in
        ('state_vector', 'quaternion', 'angular_velocity')}
    assert saved['initial_state']['reaction_wheels']['0']['initial_speed'] == [1., -2., 3., -4.]
    assert saved['resources'] == {}  # Ресурсная модель не выдумывается из SOAP.
    prepared, issues = prepare_payload(restored.scenario.config['soap_payload'], source_dir=tmp_path,
        run_dir=tmp_path/'sandbox', files_dir=tmp_path/'files')
    assert not issues
    expected = deepcopy(source)
    q = source['spacecraft']['quaternion']
    expected['spacecraft']['quaternion'] = pytest.approx([x / math.hypot(*q) for x in q], abs=1e-15)
    for key in ('spacecraft', 'geometry', 'control_systems', 'forces', 'attitude_modes', 'simulation'):
        assert prepared[key] == expected[key]
    assert all(str(tmp_path/'sandbox') in path for path in prepared['filenames']['output'].values())
    prepared['control_systems']['reaction_wheels']['parameters'][0]['dump_speed'] = 99.
    assert restored.to_dict() == original and intent.to_dict() == original

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
