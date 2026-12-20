"""Training §17: буквальные файлы/отсчёты; никакой физики SOAP или обучения."""

import json
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from soap_adapter.output_info import COLUMNS, parse_output_info
from soap_adapter.outputs import inspect_artifacts
from soap_adapter.simulator import SoapSimulator
from tests.fixtures.dataset import (
    FixtureTrainingDomain,
    input_factory as input_factory,
    manifest_factory as manifest_factory,
)
from tests.planner.training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation as ready_evaluation

from planner.domain.simulation import SimulatorResultEnvelope
from planner.domain import DynamicConstraintFeedback, Violation
from planner.plugins.training.core.storage import read_json
from planner.plugins.training.graph_transformer.data.episodes import episode_record
from planner.plugins.training.graph_transformer.environment.adapters import SpacecraftTrainingDomain
from planner.plugins.training.graph_transformer.metrics.spacecraft.labels import rollout_summary
from soap_adapter.contracts import SimulationStatus
from tests.planner.spacecraft.soap.test_outputs_and_runner import EPHEMERIS_COLUMNS, write_table
from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
from tests.planner.spacecraft.soap.test_soap_execution_contract import payload

HEADER = ' '.join(COLUMNS) + '\n'
ROWS = ('2026-1-1T0:0:0 stop 1 10 10 1 -2 3 4 0\n'
        '2026-1-1T0:0:10 slew 0 30 70.4307 0 0 0 0 0\n'
        '2026-1-1T0:0:40 dump 1 20 8 0.5 -1 0 2 -0.001\n'
        '2026-1-1T0:1:0 scan 1 2 2 0 0 0 0 0\n')


@pytest.mark.parametrize("preamble", ["", "Calculation_time 23.75\n"])
def test_all_reported_native_fields_preserved_without_science_or_mass_inference(tmp_path, preamble):
    path = tmp_path/'output_info.txt'; path.write_text(preamble + HEADER + ROWS)
    summary = parse_output_info(path)
    stop, slew, dump, scan = summary['records']
    assert stop == {'row_index': 0, 'start_time_utc': '2026-01-01T00:00:00Z', 'mode': 'stop',
                    'isObserved': True, 'duration_s': 10., 'sd_time_s': 10., 'momentum_nms': [1., -2., 3., 4.], 'fuel_raw': 0.}
    assert slew['isObserved'] is False and slew['sd_time_s'] == 70.4307 and slew['duration_s'] == 30.
    assert dump['mode'] == 'dump' and dump['sd_time_s'] == 8. and dump['fuel_raw'] == -.001
    assert scan['mode'] == 'scan'
    assert summary['label_source']['units']['fuel_raw'] is None
    assert 'fuel_kg' not in dump and 'simulation_success' not in summary


@pytest.mark.parametrize('size', [0, 1, 3, 6])
def test_momentum_vector_width_is_preserved_without_fixed_wheel_count(tmp_path, size):
    path = tmp_path/'output_info.txt'
    path.write_text(HEADER + '2026-01-01T00:00:00Z dump 1 2 1 ' + ' '.join(['.5']*size + ['.125']) + '\n')
    row = parse_output_info(path)['records'][0]
    assert row['momentum_nms'] == [.5]*size and row['fuel_raw'] == .125


@pytest.mark.parametrize('damage', [
    'START_TIME MODE\n', HEADER + ROWS.replace('stop 1', 'stop true'),
    HEADER + ROWS.replace('stop', 'unknown'), HEADER + ROWS.replace('70.4307', 'nan'),
    HEADER + ROWS.replace('70.4307', 'inf'), HEADER + ROWS.replace('70.4307', '-1'),
    HEADER + ROWS.replace('2026-1-1T0:0:0', 'not-time'),
    HEADER + '2026-1-1T0:0:0 stop 1 10\n', HEADER + ROWS + '\x00'])
def test_invalid_output_info_is_not_accepted_as_physical_labels(tmp_path, damage):
    path = tmp_path/'output_info.txt'; path.write_text(damage)
    code = '2267_SOAP_TIME_INVALID' if 'not-time' in damage else '1197_SIMULATOR_ARTIFACT_INVALID'
    with pytest.raises(ValueError, match=code): parse_output_info(path)


def tables(root, *, end=1):
    write_table(root/'ephemeris.txt', EPHEMERIS_COLUMNS,
        ['2026-1-1T0:0:0 1 2 3 4 5 6 1 0 0 0', f'2026-1-1T0:0:{end} 2 3 4 5 6 7 1 0 0 0'], '#End of header')
    write_table(root/'telemetry.txt', ('timestamp', 'rw_1'),
        ['2026-1-1T0:0:0 1', f'2026-1-1T0:0:{end} 2'], '#End of YAML header')
    (root/'output_info.txt').write_text(HEADER + '2026-1-1T0:0:0 stop 1 1 1 2 0\n')
    return {'simulation': {'start_time': '2026-01-01T00:00:00Z', 'interval': 1, 'step': 1, 'output_step': 1}}


@pytest.mark.parametrize('failure', ['short_horizon', 'missing_telemetry', 'invalid_info'])
def test_failed_artifacts_keep_available_native_state_and_do_not_claim_success(tmp_path, failure):
    source = tables(tmp_path)
    if failure == 'short_horizon': source['simulation']['interval'] = 10
    elif failure == 'missing_telemetry': (tmp_path/'telemetry.txt').unlink()
    else: (tmp_path/'output_info.txt').write_text(HEADER + ROWS.replace('70.4307', 'nan'))
    report = inspect_artifacts(tmp_path, source)
    assert not report.complete and report.issues
    assert report.final_state['position_km'] == [2., 3., 4.]
    assert (report.action_outcomes is None) is (failure == 'invalid_info')


@pytest.mark.parametrize('failure', [None, 'exit', 'flag'])
def test_fake_backend_publishes_structured_artifact_and_retains_failed_state(tmp_path, failure):
    lifecycle = FakeLifecycle(tmp_path)
    # Подставной executable пишет две строки. Ошибка — только literal stderr.
    if failure == 'exit':
        with lifecycle.executable.open('a') as stream:
            stream.write('\nprint("literal failure", file=sys.stderr)\nraise SystemExit(2)\n')
    elif failure == 'flag':
        with lifecycle.executable.open('a') as stream:
            stream.write('\nwith Path(outputs["output_info_path"]).open("a") as stream:\n'
                         '    stream.write(f"{stamp(0)} slew 0 1 2 0 0 0 0 0\\n")\n')
    result = SoapSimulator(root=tmp_path, lifecycle=lifecycle, data_root=(tmp_path) / 'data').run(payload())
    assert result.ok is (failure is None)
    assert result.status == {None: SimulationStatus.SUCCESS, 'exit': SimulationStatus.FAILED,
                             'flag': SimulationStatus.INFEASIBLE}[failure]
    assert result.final_state['position_km'] == [2., 3., 4.]
    from pathlib import Path
    summary = json.loads(Path(result.artifacts['action_outcomes']).read_text())
    if failure == 'flag':
        assert summary['records'][0]['isObserved'] is False
        assert any(issue.code == '1214_SOAP_ACTION_NOT_OBSERVED' for issue in result.issues)
    else:
        assert summary['records'] == []  # пустая таблица не становится нулевым действием
    saved = json.loads(Path(result.artifacts['result']).read_text())
    assert saved['artifacts']['action_outcomes'] == result.artifacts['action_outcomes']
    assert saved['final_state'] == result.final_state and saved['ok'] is (failure is None)


def execution_fixture():
    return NS(success=False, final_state={'time': '2026-01-01T00:01:00Z', 'position_km': [1., 2., 3.],
            'velocity_km_s': [4., 5., 6.], 'quaternion_wxyz': [1., 0., 0., 0.],
            'angular_velocity_body_rad_s': [.1, .2, .3], 'wheel_momenta_nms': [2.],
            'momentum_dumps': [{'complete': False, 'dump_goal_id': 'dump'}], 'resources': {'battery_charge_ah': 7.}},
        feedback=DynamicConstraintFeedback(name='feedback', realized_durations={'dump': 8.},
            violations=[Violation(name='pointing', code='0909_POINTING_NOT_CONFIRMED', message='fixture', activity_ids=['scan'])]),
        executed_actions=[NS(name='stop')], telemetry=[{'table': 'telemetry', 'wheel_1_margin_nms': 8.},
            {'table': 'telemetry', 'wheel_1_margin_nms': 4.}, {'table': 'resources', 'wheel_1_margin_nms': -100.}])


@pytest.mark.parametrize('retain', [False, True])
def test_training_cas_summary_keeps_all_physical_fields_and_raw_policy(ready_evaluation, tmp_path, retain):
    data = ready_evaluation
    tables(tmp_path)
    outcomes = parse_output_info(tmp_path/'output_info.txt')
    (tmp_path/'action_outcomes.json').write_text(json.dumps(outcomes))
    execution = execution_fixture()
    before = deepcopy(execution.final_state)
    native = {'ok': True, 'status': 'SUCCESS', 'run_id': 'literal', 'request_id': 'request',
              'final_state': deepcopy(execution.final_state),
              'artifacts': {key: str(tmp_path/name) for key, name in (
                  ('ephemeris', 'ephemeris.txt'), ('telemetry', 'telemetry.txt'),
                  ('output_info', 'output_info.txt'), ('action_outcomes', 'action_outcomes.json'))}}
    execution.provenance = {'soap_result': SimulatorResultEnvelope.from_native(native, simulator='soap').to_dict()}
    label = {'provenance': {}}
    SpacecraftTrainingDomain().retain_rollout_outputs(data.planner, execution, label, retain_raw=retain)
    summary = label['physical_summary']
    assert summary['simulation_success'] is False and summary['native_result']['ok'] is True
    assert summary['native_result']['request_id'] == 'request'
    assert summary['final_orbit']['position_km'] == [1., 2., 3.]
    assert summary['final_orbit']['velocity_km_s'] == [4., 5., 6.]
    assert summary['final_quaternion_wxyz'] == [1., 0., 0., 0.]
    assert summary['angular_velocity_body_rad_s'] == [.1, .2, .3]
    assert summary['wheel_momenta_nms'] == [2.] and summary['minimum_wheel_margins_nms'] == {'wheel_1_margin_nms': 4.}
    assert summary['realized_durations'] == {'dump': 8.}
    assert summary['momentum_dumps'] == [{'complete': False, 'dump_goal_id': 'dump'}]
    assert summary['telemetry_violations'][0]['code'] == '0909_POINTING_NOT_CONFIRMED'
    assert summary['executed_action_ids'] == ['stop'] and summary['action_outcomes'] == outcomes
    assert 'resources' not in summary['final_orbit']
    assert read_json(data.planner, summary['artifacts']['action_outcomes']['reference']) == outcomes
    assert summary['artifacts']['output_info']['reference']['sha256']
    assert ('reference' in summary['artifacts']['telemetry']) is retain
    assert ('reference' in summary['artifacts']['ephemeris']) is retain
    assert execution.final_state == before and not data.calls


def test_abort_summary_preserves_forecast_boundary_separately_from_full_native_batch():
    execution = execution_fixture()
    native = {'ok': True, 'final_state': deepcopy(execution.final_state)}
    execution.final_state = {'time_s': 3., 'routine_termination': {'time_s': 3.},
        'quaternion_wxyz': [0., 1., 0., 0.], 'state_samples': {'soap_ephemeris': {
            'time_s': 3., 'coord_x': 10., 'coord_y': 20., 'coord_z': 30., 'vel_x': 1., 'vel_y': 2., 'vel_z': 3.}}}
    summary = rollout_summary(execution, native, None, {})
    assert summary['final_orbit']['time_s'] == 3. and summary['final_orbit']['position_km'] == [10., 20., 30.]
    assert summary['final_quaternion_wxyz'] == [0., 1., 0., 0.]
    assert summary['native_final_state']['position_km'] == [1., 2., 3.]
    assert summary['action_outcomes'] is summary['angular_velocity_body_rad_s'] is None
    assert summary['routine_termination'] == {'time_s': 3.}


def test_postprocessing_failure_keeps_native_evidence_without_invented_twin_labels(ready_evaluation):
    native = SimulatorResultEnvelope(name='literal', simulator='soap', status='FAILED', run_id='literal',
                              final_state={'position_km': [1., 2., 3.]})
    label = {'provenance': {}}
    SpacecraftTrainingDomain().retain_rollout_failure(ready_evaluation.planner, NS(last_native_result=native), label)
    summary = label['physical_summary']
    assert summary['native_result']['ok'] is False and summary['final_orbit']['position_km'] == [1., 2., 3.]
    assert summary['simulation_success'] is summary['telemetry_violations'] is summary['action_outcomes'] is None


def test_summary_survives_public_training_stages_and_episode_reference(ready_evaluation, tmp_path):
    """Настоящие MSB/CAS стадии, подставной twin; raw файл можно удалить после сохранения."""
    from dataclasses import replace

    from tests.planner.training.graph_transformer.data.test_training_evaluation_contract import rows
    data = ready_evaluation
    data.success = False
    tables(tmp_path)
    outcomes = parse_output_info(tmp_path/'output_info.txt')
    (tmp_path/'action_outcomes.json').write_text(json.dumps(outcomes))
    native = {'ok': True, 'status': 'SUCCESS', 'run_id': 'literal', 'final_state': {},
        'artifacts': {key: str(tmp_path/name) for key, name in (
            ('output_info', 'output_info.txt'), ('action_outcomes', 'action_outcomes.json'))}}

    class Domain(FixtureTrainingDomain):
        def retain_rollout_outputs(self, planner, execution, label, *, retain_raw):
            execution.provenance['soap_result'] = SimulatorResultEnvelope.from_native(native, simulator='soap').to_dict()
            SpacecraftTrainingDomain().retain_rollout_outputs(planner, execution, label, retain_raw=retain_raw)

    plugin = data.planner.registry.plugins[0]
    data.planner.registry.plugins = (replace(plugin, training_domains={'laboratory': Domain()}),)
    simulated = data.planner.simulate_training(data.selected)
    initial = [read_json(data.planner, row['evaluation_ref'])['physical_summary'] for row in rows(data, simulated)]
    for name in ('output_info.txt', 'action_outcomes.json'):
        (tmp_path/name).unlink()
    evaluated = data.planner.run_science_generator(simulated)
    for index, row in enumerate(rows(data, evaluated)):
        episode = episode_record(data.planner, row)
        saved = read_json(data.planner, episode['evaluation_ref'])['physical_summary']
        assert saved == initial[index] and saved['simulation_success'] is False
        assert read_json(data.planner, saved['artifacts']['action_outcomes']['reference']) == outcomes
        assert saved['action_outcomes']['records'][0]['isObserved'] is True
        assert not any('fuel_raw' in key or 'row_index' in key for key in episode['metrics'])
    assert len([call for call in data.calls if call[0] == 'twin']) == 2
