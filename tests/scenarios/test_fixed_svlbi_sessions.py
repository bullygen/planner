"""Импорт фиксированных сеансов: реальные GDS/L4, контрактный fixture L3.

Синтетическая эпhemeris нужна для проверки делегирования данных. Физическую
динамику КА этот fixture не подтверждает; ей посвящён отдельный native пример.
"""

from copy import deepcopy

from astropy.time import Time, TimeDelta
import pytest

from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult, TimeWindow
from mission_planner.app.registry import default_registry
from mission_planner.domain.hierarchy import node_hash, template_actions_at_placement
from mission_planner.domain.plans import move_block, require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.spacecraft.mission import allocate_mission
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionScienceEngine
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent as sd_intent
from mission_planner.scenarios.svlbi import demo_intent as svlbi_intent
from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session


class TwinFixture:
    """Линейная синтетическая орбита и успешные masks, не модель динамики."""

    def simulate_nominal(self, plan, seed=42):
        end = plan.scenario.horizon_s
        rows = [{'table': 'ephemeris', 'time_s': float(t), 'coord_x': 100000. + .1 * t,
                 'coord_y': 200000. + .2 * t, 'coord_z': 50000. - .1 * t,
                 'vel_x': .1, 'vel_y': .2, 'vel_z': -.1} for t in range(int(end) + 1)]
        ordered = sorted(plan.actions, key=lambda a: a.start_s)
        quaternion = ordered[-1].parameters['target_quaternion_wxyz'] if ordered else plan.scenario.config['soap_payload']['spacecraft']['quaternion']
        result = TwinRunResult(name='fixture', schedule=plan.clone(), success=True, executed_actions=[a.clone() for a in plan.actions],
            telemetry=[*rows, *[{'table':'telemetry', 'time_s':a.start_s} for a in ordered]],
            telemetry_units={'time_s': 's', **{f'coord_{axis}': 'km' for axis in 'xyz'},
                                             **{f'vel_{axis}': 'km/s' for axis in 'xyz'}},
            fidelity='synthetic_contract_input', provenance={'source_kind': 'synthetic'},
            final_state={'quaternion_wxyz': quaternion, 'angular_velocity_body_rad_s': [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name='fixture-feedback'))
        # Контрактная fixture имеет отсчёт часов в начале каждого действия.
        # Условие между отсчётами не считается проверенным непрерывно; тест
        # монитора отдельно добавляет отсчёт на границе требуемой отсечки.
        from mission_planner.plugins.twin.spacecraft.spacecraft_routine_monitor import monitor_spacecraft
        return monitor_spacecraft(plan, result)


def inputs(*, science=False):
    """Три scans + calibration, на 10 SI seconds позже исходной эпохи миссии."""
    mission = sd_intent(exposure_s=3., scan_count=1)
    mission.scenario.horizon_s = 200.
    mission.goals.get_items()[0].windows = [TimeWindow(name='science', start_s=80., end_s=83.)]
    mission.scenario.config['fixed_svlbi_sessions'] = [
        {'session_id': 'session-one', 'mission_year': 1, 'start_s': 10., 'end_s': 62., 'locked': True},
        {'session_id': 'session-two', 'mission_year': 1, 'start_s': 130., 'end_s': 140., 'locked': True}]
    source = svlbi_intent(scan_count=3)
    if science:
        from scenarios.svlbi_cases import scientific_execution
        scientific = scientific_execution(station_count=3, scan_count=3).schedule.scenario
        for field in ('science', 'stations', 'sources'):
            source.scenario.config[field] = deepcopy(scientific.config[field])
        source.scenario.profile = scientific.profile.clone()
        mission.scenario.epoch_utc = (Time(scientific.epoch_utc) - TimeDelta(10., format='sec')).utc.isot + 'Z'
        mission.scenario.profile.observation = 'single_dish'
        mission.scenario.profile.science = 'single_dish_completion'
    source.scenario.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    source.scenario.epoch_utc = (Time(mission.scenario.epoch_utc) + TimeDelta(10., format='sec')).utc.isot + 'Z'
    source = GdsScheduler(TwinFixture()).plan(source)
    require_checked(source)
    return mission, source


def refined(imported):
    """L1 назначение одного SD окна, затем настоящий GDS с полным fixture prefix."""
    allocation = allocate_mission(imported, [{'window_id': 'science', 'mission_year': 1,
        'campaign_id': 'campaign', 'start_s': 70., 'end_s': 100., 'quantum_s': 1., 'allowed_modes': ['point']}])
    twin = TwinFixture()
    progress = refine_next_window(allocation, GdsScheduler(twin), twin)
    require_checked(progress.schedule)
    return progress.schedule, twin.simulate_nominal(progress.schedule)


def test_import_keeps_dates_and_requires_mission_revalidation_before_separate_l4():
    mission, source = inputs(science=True)
    originals = mission.to_dict(), source.to_dict()
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    assert (mission.to_dict(), source.to_dict()) == originals
    placement = imported.blocks[0]
    assert placement.node.mode == 'FROZEN' and placement.start_s == 10.
    assert placement.node.contract.validated_config_hashes == []
    assert placement.node.contract.science_contract['source_context']['epoch_offset_s'] == 10.
    actions = template_actions_at_placement(placement, scenario=imported.scenario)
    assert [a.start_s for a in actions] == [a.start_s + 10. for a in source.actions]
    for original, action in zip(source.actions, actions):
        if original.parameters.get('hold_for'):
            assert action.parameters['hold_for'] == placement.goal_map[original.parameters['hold_for']]
    plan, execution = refined(type(imported).from_dict(imported.to_dict()))
    assert plan.diagnostics['check_level'] == 'dynamics'
    assert plan.blocks[0].configuration_revalidation['node_hash'] == node_hash(placement.node)
    with pytest.raises(PlannerError, match='BLOCK_BOUNDS'):
        move_block(plan, 'session-one', 11., {}, name='moved')
    assert [a.to_dict() for a in plan.actions if a.block_id == 'session-one'] == [a.to_dict() for a in actions]
    with pytest.raises(PlannerError, match='SCIENCE_PROFILE_MISMATCH'):
        SingleDishObservationEngine().generate(execution)
    observer = MissionObservationEngine(default_registry())
    data = observer.generate(execution)
    result = MissionScienceEngine(default_registry()).infer(type(data).from_dict(data.to_dict()))
    assert result.metrics['requested_goals'] == result.metrics['completed_goals'] == 1
    assert result.metrics['svlbi:session-one:observations'] > 0
    assert result.metrics['svlbi:session-one:image_nrmse'] >= 0
    assert result.metrics['svlbi:session-one:image_fidelity'] > 0
    assert result.metric_units['svlbi:session-one:image_fidelity'] == '1'
    assert result.provenance['training_labels']['metrics']['svlbi:session-one:image_fidelity']['unit'] == '1'
    assert len(observer.exposure_actions(plan)) == 4  # 3 SVLBI science, 1 SD; calibration excluded
    assert len(result.inference['svlbi_sessions']) == 1


def test_import_rejects_conflicting_coordinates_window_and_unchecked_source_atomically():
    mission, source = inputs()
    original = mission.to_dict()
    source.status = 'DRAFT'
    with pytest.raises(PlannerError, match='PLAN_RECHECK_REQUIRED'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid')
    mission, source = inputs()
    conflict = deepcopy(source.scenario.config['sources'][0])
    conflict['ra_rad'] += .1
    mission.scenario.config['sources'].append(conflict)
    with pytest.raises(PlannerError, match='FIXED_SESSION_SOURCE_CONFLICT'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid')
    mission, source = inputs()
    mission.scenario.config['fixed_svlbi_sessions'][0]['end_s'] = 20.
    with pytest.raises(PlannerError, match='FIXED_SESSION_WINDOW'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid')
    mission, source = inputs()
    assert mission.to_dict() == original
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    with pytest.raises(PlannerError, match='FIXED_SESSION_DUPLICATE'):
        import_fixed_session(imported, source, session_id='session-one', name='invalid')


def test_mission_l4_uses_actual_orbit_and_failed_execution_masks():
    """Орбита source не заменяет миссионную; неисполненный scan не даёт visibility."""
    import numpy as np
    mission, source = inputs(science=True)
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    plan, execution = refined(imported)
    observer = MissionObservationEngine(default_registry())
    first = observer.generate(execution).arrays['svlbi_sessions']['session-one']
    changed = execution.clone()
    for row in changed.telemetry:
        if row['table'] == 'ephemeris':
            row['coord_x'] += 1000.
    second = observer.generate(changed).arrays['svlbi_sessions']['session-one']
    assert not np.allclose(first['arrays']['uvw_lambda'], second['arrays']['uvw_lambda'])
    failed = next(a for a in changed.executed_actions if a.kind == 'science_scan')
    changed.executed_actions = [a for a in changed.executed_actions if a.name != failed.name]
    changed.success = False
    partial = observer.generate(changed)
    assert len(partial.arrays['svlbi_sessions']['session-one']['records']) < len(first['records'])
    assert not any(r['scan_id'] == failed.name for r in partial.arrays['svlbi_sessions']['session-one']['records'])
    assert MissionScienceEngine(default_registry()).infer(partial).metrics['completed_goals'] == 1
    tampered = plan.clone()
    tampered.blocks[0].node.contract.science_contract['source_context']['epoch_offset_s'] += 1.
    with pytest.raises(PlannerError):
        observer.exposure_actions(tampered)


def test_fixed_session_resource_effects_persist_into_later_single_dish():
    """Около ста ресурсных интервалов; без SOAP, годового расчёта и обучения."""
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
    from mission_planner.scenarios.svlbi import demo_resources
    mission, source = inputs()
    plan, _ = refined(import_fixed_session(mission, source, session_id='session-one', name='imported'))
    plan.scenario.config['resources'] = demo_resources(plan.scenario.horizon_s)
    plan.scenario.config['resources'].pop('thermal')  # Здесь проверяются только энергия/накопители.
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors
    absent = plan.clone()
    absent.actions = [a for a in absent.actions if a.block_id != 'session-one']
    errors, _, without_session = spacecraft_resource_trace(absent)
    assert not errors
    assert sum(final['storage_used_bytes']) > sum(without_session['storage_used_bytes'])
    assert final['battery_charge_ah'] < without_session['battery_charge_ah']
    last_session = max(a.get_end_s() for a in plan.actions if a.block_id == 'session-one')
    retained = next(row['storage_used_bytes'] for row in trace if row['time_s'] == last_session)
    later_science = next(a for a in plan.actions if a.kind == 'point' and a.block_id != 'session-one')
    during_science = next(row for row in trace if later_science.name in row['active_actions'])
    assert during_science['storage_used_bytes'] == retained


@pytest.mark.parametrize('mission_epoch,source_epoch', [
    ('2016-12-31T23:59:55Z', '2017-01-01T00:00:04Z'),
    ('2016-12-31T23:58:55Z', '2016-12-31T23:59:05Z'),
    ('2016-12-31T23:56:40Z', '2016-12-31T23:56:50Z'),
])
def test_import_rejects_unsupported_soap_leap_second_without_changing_dates(mission_epoch, source_epoch):
    """Между эпохами, внутри горизонта и сама leap second не округляются молча."""
    from mission_planner.plugins.scheduler.checker import check_schedule
    mission, source = inputs()
    mission.scenario.epoch_utc, source.scenario.epoch_utc = mission_epoch, source_epoch
    source = check_schedule(source, dynamics=True, spacecraft_twin=TwinFixture())
    original = mission.to_dict(), source.to_dict()
    with pytest.raises(PlannerError, match='FIXED_SESSION_TIME_SCALE_UNSUPPORTED'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid')
    assert (mission.to_dict(), source.to_dict()) == original


def test_custom_l4_profiles_are_preserved_and_resolved_in_planner_registry():
    """Расширения обоих научных режимов выбираются из registry текущего проекта."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.registry import default_registry, engine_spec
    from mission_planner.domain import MissionProject
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine

    class Extension:
        """Записывает контракт вызова вокруг настоящего L4; наука не подменяется."""
        SCENARIOS = ('spacecraft', 'svlbi')

        def __init__(self, engine, kind, plugin_id):
            self.base, self.calls = engine, []
            self.spec = engine_spec(type(self), kind, plugin_id)

        def exposure_actions(self, schedule):
            return self.base.exposure_actions(schedule)

        def generate(self, execution, seed=42):
            self.calls.append(execution.schedule.scenario.scenario)
            result = self.base.generate(execution, seed)
            result.provenance['extension'] = self.spec.plugin_id
            return result

        def infer(self, data):
            self.calls.append(data.scenario.scenario)
            result = self.base.infer(data)
            result.provenance['extension'] = self.spec.plugin_id
            return result

    original_registry = default_registry()
    planner = MissionPlanner(MissionProject(name='extensions'), registry=original_registry)
    extensions = [Extension(SingleDishObservationEngine(), 'observation', 'custom_sd_observation'),
                  Extension(SingleDishScienceEngine(), 'science', 'custom_sd_science'),
                  Extension(VisibilityObservationEngine(), 'observation', 'custom_vlbi_observation'),
                  Extension(VisibilityScienceEngine(), 'science', 'custom_vlbi_science')]
    # Регистрация после создания planner выявляет случайную привязку к исходному registry.
    for engine in extensions:
        planner.registry.register(engine)
    mission, source = inputs(science=True)
    mission.scenario.profile.observation, mission.scenario.profile.science = 'custom_sd_observation', 'custom_sd_science'
    source.scenario.profile.observation, source.scenario.profile.science = 'custom_vlbi_observation', 'custom_vlbi_science'
    source = check_schedule(source, dynamics=True, spacecraft_twin=TwinFixture())
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    _, execution = refined(imported)
    data = planner.synthesize(execution)
    result = planner.infer(data)
    assert data.arrays['single_dish']['provenance']['extension'] == 'custom_sd_observation'
    assert data.arrays['svlbi_sessions']['session-one']['provenance']['extension'] == 'custom_vlbi_observation'
    assert result.inference['single_dish']['provenance']['extension'] == 'custom_sd_science'
    assert result.inference['svlbi_sessions']['session-one']['provenance']['extension'] == 'custom_vlbi_science'
    assert [engine.calls for engine in extensions] == [['spacecraft'], ['spacecraft'], ['svlbi'], ['svlbi']]
    assert ('science', 'custom_sd_science') not in original_registry.engines


def test_worker_import_and_session_image_survive_project_roundtrip(tmp_path):
    """Два настоящих worker jobs; source L3 и миссионная телеметрия — fixture."""
    from mission_planner.app.job_manager import JobManager
    from mission_planner.app.worker import run_worker
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    project = store.create('sessions')
    mission, source = inputs(science=True)
    for item in (mission, source):
        project.add_item(item)
    store.save('sessions', project)
    manager = JobManager(store)
    job = manager.enqueue('sessions', 'run_task', mission.name,
        {'task': 'import_fixed_session', 'source_schedule_name': source.name, 'session_id': 'session-one'}, 'test', project.fingerprint())
    run_worker(tmp_path, once=True)
    final = manager.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    project = store.open('sessions')
    imported = project.get_item(final['result_name'])
    _, execution = refined(imported)
    data = MissionObservationEngine(default_registry()).generate(execution)
    project.add_item(data)
    store.save('sessions', project)
    expected = MissionScienceEngine(default_registry()).infer(data).inference['svlbi_sessions']['session-one']['metrics']
    job = manager.enqueue('sessions', 'run_task', data.name, {'task': 'infer_session', 'session_id': 'session-one'}, 'test', project.fingerprint())
    run_worker(tmp_path, once=True)
    final = manager.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    result = store.open('sessions').get_item(final['result_name'])
    assert result.metrics == expected
    assert result.provenance['session_id'] == 'session-one'
    assert result.inference['reconstructed_image']
