"""КРСДБ §20: MSB, adapter, заданные 17 строк, L3, сохранение.

Подставной executable записывает исходные position/quaternion и нулевые скорости.
Это проверка передачи/сохранения данных; динамика SOAP не исполняется.
"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from planner import MissionPlanner
from planner.runtime.registry import default_registry
from soap_adapter.simulator import SoapSimulator
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.storage.local_project_store import ProjectStore, file_digest
from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
from tests.planner.interferometry.test_svlbi_sequence import plan


@pytest.mark.parametrize('failed_flag', [False, True])
def test_public_simulate_retains_actual_native_inputs_outputs_and_l3_state(tmp_path, failed_flag):
    candidate = plan(1)
    assert candidate.status == 'FEASIBLE' and candidate.scenario.horizon_s == 16.
    original = deepcopy(candidate.to_dict())
    root = tmp_path/'soap'; root.mkdir()
    lifecycle = FakeLifecycle(root)
    # Никакого интегратора: фиксированные значения во всех 17 отсчётах.
    with lifecycle.executable.open('a') as stream:
        stream.write(r'''
body = payload['spacecraft']
points = range(17)
table(outputs['save_path'], ['timestamp', 'coord_x', 'coord_y', 'coord_z',
      'vel_x', 'vel_y', 'vel_z', 'quat_w', 'quat_x', 'quat_y', 'quat_z'],
      [stamp(t)+' '+' '.join(map(str, [*body['state_vector'], *body['quaternion']])) for t in points])
table(outputs['telemetry_path'], ['timestamp', 'rw_1', 'rw_2', 'rw_3', 'rw_4',
      'omega_x', 'omega_y', 'omega_z', 'delta_v_total_m_s', 'propellant_used_kg'],
      [stamp(t)+' 0 0 0 0 0 0 0 0 0' for t in points])
with Path(outputs['output_info_path']).open('a') as report:
    report.write(stamp(0)+' stop FLAG 2 1.25 0 0 0 0 0\n')
    report.write(stamp(2)+' stop 1 10 9.5 0 0 0 0 0\n')
'''.replace('FLAG', '0' if failed_flag else '1'))
    simulator = SoapSimulator(root=root, lifecycle=lifecycle, data_root=(root) / 'data')
    registry = default_registry()
    registry.engines[('twin', 'soap')] = SoapTwin(simulator=simulator)
    store = ProjectStore(tmp_path/'projects'); project = store.create('rollout')
    project.add_item(candidate)
    planner = MissionPlanner(project, registry=registry, artifact_store=store, payload_threshold_bytes=1)
    compact = planner.simulate(candidate, seed=71)
    assert candidate.to_dict() == original
    assert compact.telemetry == [] and compact.payload_refs['telemetry'].size_bytes > 0
    store.save(project.name, project)
    reopened = store.open(project.name)
    result = MissionPlanner(reopened, artifact_store=store).materialize(reopened.get_item(compact.name))
    assert result.success is not failed_flag
    assert len(result.executed_actions) == (0 if failed_flag else 2)
    final = result.final_state
    body = candidate.scenario.config['soap_payload']['spacecraft']
    assert final['position_km'] == body['state_vector'][:3]
    assert final['velocity_km_s'] == body['state_vector'][3:]
    assert final['quaternion_wxyz'] == body['quaternion']
    assert final['wheel_momenta_nms'] == [0.]*4
    assert final['angular_velocity_body_rad_s'] == [0.]*3
    assert 'battery_charge_ah' in final['resources']
    assert sum(final['resources']['storage_used_bytes']) == pytest.approx(20e9)
    assert len(result.feedback.resource_profiles) > 0
    native_rows = [r for r in result.telemetry if r.get('table') == 'telemetry']
    assert len(native_rows) == 17
    assert all(r['wheel_1_margin_nms'] == candidate.scenario.config['wheel_momentum_limits_nms'][0] for r in native_rows)
    errors = [r['pointing_error_rad'] for r in result.telemetry if 'pointing_error_rad' in r]
    assert errors and max(errors) == pytest.approx(0., abs=1e-12)
    assert result.telemetry_units['rw_1'] == 'N m s'
    assert result.telemetry_units['pointing_error_rad'] == 'rad'
    assert bool(result.feedback.violations) is failed_flag
    native = result.provenance['soap_result']
    assert native['release'] == 'v-test' and native['commit'] == 'a'*40
    assert result.provenance['position_series']['provider'] == 'SOAP v-test'
    assert result.provenance['position_series']['epoch_utc'] == candidate.scenario.epoch_utc
    assert native['ok'] is not failed_flag
    assert result.provenance['seed'] == 71
    artifacts = native.native_artifacts
    assert {'input', 'result', 'provenance', 'ephemeris', 'telemetry', 'output_info', 'action_outcomes'} <= artifacts.keys()
    assert Path(artifacts['run_directory']).is_dir()
    assert all(Path(path).is_file() for key, path in artifacts.items() if key != 'run_directory')
    prepared = json.loads(Path(artifacts['input']).read_text())
    assert prepared['simulation']['interval'] == 16.
    assert prepared['spacecraft'] == body
    passport = json.loads(Path(artifacts['provenance']).read_text())
    assert passport['inputs_unchanged']
    assert passport['before']['input_sha256'] == file_digest(Path(artifacts['input']))
    outcomes = json.loads(Path(artifacts['action_outcomes']).read_text())
    assert [r['duration_s'] for r in outcomes['records']] == [2., 10.]
    assert [r['sd_time_s'] for r in outcomes['records']] == [1.25, 9.5]
    # Заданные native длительности не заменяются duration расписания или временем repair.
    assert outcomes['records'][0]['isObserved'] is not failed_flag
    assert result.feedback.realized_durations == {}
