"""Training §§14–15: базовый JSON и execution patch; без процесса SOAP/обучения."""

from copy import deepcopy
from importlib.resources import files
from types import SimpleNamespace as NS

import pytest

from mission_planner.domain import Action
from mission_planner.errors import PlannerError
from soap_adapter import SoapSimulator
from soap_adapter.payload import load_payload, with_actions
from mission_planner.plugins.twin.spacecraft.soap_twin import action_sequence
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin


def actions():
    """Пять понятий vocabulary; idle допускает none или заданное удержание."""
    values = [('slew_to_target', 0., {'kind': 'slew', 'quaternion_wxyz': [0., 1., 0., 0.]}),
              ('hold_attitude', 2., {'kind': 'stop'}),
              ('scan', 4., {'kind': 'scan', 'velocity_rad_s': [0., 0., .001]}),
              ('momentum_dump', 6., {'kind': 'dump'}),
              ('idle', 8., {'kind': 'none'}), ('idle', 9., {'kind': 'stop'})]
    return [Action(name=f'a{i}', goal_id=f'g{i}', kind=kind, target_id='', start_s=start, duration_s=1.,
                   parameters={'soap': mode, 'produces_observations': False})
            for i, (kind, start, mode) in enumerate(values)]


def payload():
    return load_payload(files('soap_adapter').joinpath('examples/spectrr_short.json'))[0]


def test_complete_action_vocabulary_maps_explicit_modes_without_changing_base():
    source = payload(); original = deepcopy(source)
    commands = actions(); before = [a.to_dict() for a in commands]
    sequence = action_sequence(NS(actions=list(reversed(commands))))
    assert [(a.kind, a.start_s) for a in sequence] == [('slew', 0.), ('stop', 2.), ('scan', 4.), ('dump', 6.), ('stop', 9.)]
    mapped = with_actions(source, sequence)
    assert source == original and [a.to_dict() for a in commands] == before
    assert {key: value['count'] for key, value in mapped['attitude_modes'].items()} == {
        'slew_motion': 1, 'stop_motion': 2, 'scan_motion': 1, 'dump': 1}
    assert mapped['attitude_modes']['slew_motion']['parameters'][0]['quaternion'] == [0., 1., 0., 0.]
    assert mapped['attitude_modes']['scan_motion']['parameters'][0]['velocity'] == [0., 0., .001]
    assert mapped['simulation']['interval'] == 10.
    assert {k: v for k, v in source.items() if k not in {'simulation', 'attitude_modes'}} == {
        k: v for k, v in mapped.items() if k not in {'simulation', 'attitude_modes'}}
    mapped['spacecraft']['inertia_tensor'][0] += 1.
    assert source == original


def test_adapter_sequence_copies_nested_base_and_replaces_previous_modes(tmp_path):
    class Capture(SoapSimulator):
        def _execute(self, prepared, **kwargs):
            return prepared
    base = payload(); original = deepcopy(base)
    simulator = Capture(root=tmp_path / 'soap', auto_update=False)
    first = simulator.run_sequence(base, action_sequence(NS(actions=actions())))
    second = simulator.run_sequence(base, [])
    assert base == original
    assert first['attitude_modes'] and second['attitude_modes'] == {}
    assert second['simulation']['interval'] == base['simulation']['interval']
    first['control_systems']['reaction_wheels']['parameters'][0]['initial_speed'][0] = 1.
    assert base == original


@pytest.mark.parametrize('parameters', [{}, {'soap': {'kind': 'invented'}}])
def test_missing_mapping_fails_without_inventing_an_attitude_command(parameters):
    command = actions()[0]; command.parameters = parameters
    with pytest.raises(PlannerError, match='ROUTINE_ADAPTER_MISSING'):
        action_sequence(NS(actions=[command]))


def test_twin_changes_only_execution_epoch_horizon_and_commands_before_adapter():
    from spacecraft.test_spacecraft_thermal_contract import plan
    candidate = plan()
    before = deepcopy(candidate.to_dict())
    base = deepcopy(candidate.scenario.config['soap_payload'])
    captured = {}
    class ReachedAdapter(Exception): pass
    class Capture:
        def run_sequence(self, payload, sequence, **kwargs):
            captured.update(payload=payload, sequence=sequence)
            raise ReachedAdapter()
    twin = SoapTwin(simulator=Capture())
    twin.last_native_result = object()
    with pytest.raises(ReachedAdapter):
        twin.simulate_nominal(candidate)
    assert twin.last_native_result is None
    assert candidate.to_dict() == before
    expected = deepcopy(base)
    expected['simulation']['start_time'] = candidate.scenario.epoch_utc.removesuffix('Z')
    expected['simulation']['interval'] = candidate.scenario.horizon_s
    assert captured['payload'] == expected
    captured['payload']['spacecraft']['inertia_tensor'][0] += 1.
    assert candidate.scenario.config['soap_payload'] == base


def test_native_result_available_when_postprocessing_raises(monkeypatch):
    from spacecraft.test_spacecraft_thermal_contract import plan
    from mission_planner.plugins.twin.spacecraft import soap_twin
    from mission_planner.ports.simulator import SimulationResult, SimulationStatus
    result = SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id='literal-result')
    class Capture:
        def run_sequence(self, *args, **kwargs): return result
    def fail(*args): raise RuntimeError('fixture parser error')
    monkeypatch.setattr(soap_twin, 'telemetry_rows', fail)
    twin = SoapTwin(simulator=Capture())
    with pytest.raises(RuntimeError, match='fixture parser error'):
        twin.simulate_nominal(plan())
    assert twin.last_native_result.run_id == result.run_id
    assert twin.last_native_result.request_id and result.request_id is None


@pytest.mark.parametrize('limits', [None, {}, '1234', [], [1.], [1., 2., 3., 4., 5.],
                                  [0., 1., 1., 1.], [-1., 1., 1., 1.],
                                  [True, 1., 1., 1.], ['1', 1., 1., 1.]])
def test_invalid_wheel_limits_do_not_launch_native_or_mutate_plan(limits):
    """Неверная настройка APS отбрасывается до дорогостоящего propagate."""
    from spacecraft.test_spacecraft_thermal_contract import plan
    from mission_planner.plugins.scheduler.checker import check_schedule
    candidate = plan()
    candidate.scenario.config['wheel_momentum_limits_nms'] = limits
    candidate = check_schedule(candidate)
    before = candidate.to_dict()
    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail('Пределы APS должны проверяться до SOAP')
    twin = SoapTwin(simulator=NoNative())
    with pytest.raises(PlannerError, match='PHYSICAL_INPUT_INVALID'):
        twin.simulate_nominal(candidate)
    assert candidate.to_dict() == before and twin.last_native_result is None


@pytest.mark.parametrize('missing', ['wheel_momentum_limits_nms', 'reaction_wheels'])
def test_missing_wheel_input_is_a_configuration_error_before_native(missing):
    from spacecraft.test_spacecraft_thermal_contract import plan
    from mission_planner.plugins.scheduler.checker import check_schedule
    candidate = plan()
    parent = candidate.scenario.config
    if missing == 'reaction_wheels':
        parent = parent['soap_payload']['control_systems']
    del parent[missing]
    candidate = check_schedule(candidate)
    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail('Отсутствующий вход должен проверяться до SOAP')
    with pytest.raises(PlannerError, match='PHYSICAL_INPUT_INVALID'):
        SoapTwin(simulator=NoNative()).simulate_nominal(candidate)
