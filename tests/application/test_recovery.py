"""Recovery: короткие контракты неизвестного прибора и КА, без реального SOAP."""

from copy import copy, deepcopy

import pytest

from mission_planner.app.registry import default_registry, engine_spec
from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.twin.spacecraft import spacecraft_recovery
from mission_planner.plugins.twin.recovery import assess_recovery, repair_case, validate_configuration
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import SUPPORTED
from application.test_science_degradation import fixture as lab_fixture
from spacecraft.test_spacecraft_events import context


class LabRecovery:
    @staticmethod
    def validate_event(scenario, registry, event, **options):
        if set(event) != {'offset_s'} or event['offset_s'] not in (0., 2.):
            raise PlannerError('LAB_EVENT_INVALID', 'Нужен явный offset_s')

    @staticmethod
    def prepare(schedule, event, **options):
        draft = schedule.clone()
        draft.scenario.config['offset_s'] = event['offset_s']
        return draft, {'event': deepcopy(event)}


class LabScheduler:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.twin = None
        self.spec = engine_spec(type(self), 'scheduler', 'gds', physical_checks=True,
                                local_window=True, block_configuration_revalidation=True)

    def with_twin(self, twin):
        result = copy(self)
        result.twin = twin
        return result

    def plan(self, intent):
        raise NotImplementedError('Fixture восстанавливает только существующий план')

    def check(self, draft, *, twin, revalidate_block_configuration=False):
        return check_schedule(draft, dynamics=True, twin=twin)

    def repair(self, draft, feedback, **options):
        return self.check(draft, twin=self.twin)


def laboratory():
    plan, registry = lab_fixture()
    plan.diagnostics['check_level'] = 'dynamics'
    registry.resolve('twin', plan.scenario).recovery_model = lambda: LabRecovery
    registry.register(LabScheduler())
    config = {'mode': 'recovery', 'seed': 53, 'cvar_alpha': .75,
        'science_degradation': [{'name': 'delay', 'metric': 'duration', 'direction': 'min', 'unit': 'ms'}],
        'cases': [{'name': str(v), 'probability': p, 'event': {'offset_s': v},
                   'window_s': [0., 10.], 'goal_ids': ['measurement']} for v, p in [(0., .75), (2., .25)]]}
    return plan, registry, config


def test_recovery_unknown_instrument_uses_paired_science_without_domain_extensions():
    plan, registry, config = laboratory()
    before = plan.to_dict()
    result = assess_recovery(plan, registry, config)
    assert result['confirmed_repair_probability'] == 1.
    assert result['repair_distance'] is None
    assert result['science_loss.delay.mean'] == pytest.approx(500.)
    assert result['science_loss.delay.cvar'] == pytest.approx(2000.)
    assert result['metric_units']['science_loss.delay.mean'] == 'ms'
    assert plan.to_dict() == before
    # Физическая проверка repair (seed snapshot) предшествует научной паре (seed опыта).
    assert registry.resolve('twin', plan.scenario).calls == [(0., 53), (0., 42), (0., 53), (2., 42), (2., 53)]
    assert all(row['decision_changes'] == [] for row in result['samples'])


@pytest.mark.parametrize('change', [{'seed': True}, {'cvar_alpha': float('nan')}, {'quantiles': [True]}, {'cases': []}])
def test_recovery_invalid_common_contract_precedes_simulation(change):
    plan, registry, config = laboratory()
    with pytest.raises(PlannerError):
        assess_recovery(plan, registry, config | change)
    assert not registry.resolve('twin', plan.scenario).calls


def test_unknown_metric_stays_null_and_contract_error_is_not_a_physical_failure():
    plan, registry, config = laboratory()
    config['science_degradation'][0]['metric'] = 'absent'
    result = assess_recovery(plan, registry, config)
    assert result['science_loss.delay.mean'] is None
    assert result['science_degradation']['delay']['unavailable_probability_mass'] == 1.
    config['cases'][1]['event'] = {'offset_s': 99.}
    with pytest.raises(PlannerError, match='LAB_EVENT_INVALID'):
        assess_recovery(plan, registry, config)


@pytest.mark.parametrize('code', ['LOCKED_PLAN', 'WINDOW_FEEDBACK_OUTSIDE'])
def test_protected_repair_keeps_unknown_science_probability_mass(code):
    plan, registry, config = laboratory()

    class ProtectedScheduler(LabScheduler):
        def repair(self, draft, feedback, **options):
            if draft.scenario.config['offset_s']:
                raise PlannerError(code, 'Изменение затрагивает защищённую часть')
            return super().repair(draft, feedback, **options)

    registry.engines[('scheduler', 'gds')] = ProtectedScheduler()
    result = assess_recovery(plan, registry, config)
    assert result['confirmed_repair_probability'] == .75
    assert result['science_degradation']['delay']['unavailable_probability_mass'] == .25
    assert result['science_loss.delay.mean'] is None
    row = result['samples'][1]
    assert row['error']['code'] == code and row['error_phase'] == 'repair'
    assert not row['repair_success'] and row['decision_changes'] is None
    assert registry.resolve('twin', plan.scenario).calls == [(0., 53), (0., 42), (0., 53)]


def test_invalid_recovery_plugin_feedback_is_not_hidden_as_repair_failure():
    plan, registry, config = laboratory()

    class InvalidFeedback(LabRecovery):
        @staticmethod
        def repair_feedback(draft):
            return {'duration': 2.}

    registry.resolve('twin', plan.scenario).recovery_model = lambda: InvalidFeedback
    with pytest.raises(PlannerError, match='RECOVERY_MODEL_INVALID'):
        assess_recovery(plan, registry, config)


def craft_registry(twin):
    registry = default_registry()
    twin.spec.capabilities['fault_models'] = list(SUPPORTED)
    twin.spec.capabilities['hardware_data_masks'] = True
    twin.recovery_model = lambda: spacecraft_recovery
    registry.engines[('twin', 'soap')] = twin
    registry.engines[('scheduler', 'gds')] = GdsScheduler(spacecraft_twin=twin)
    return registry


def case(parent, end=2400.):
    return {'event': {'at_s': 600., 'failures': [{'type': 'target_unavailable',
        'source_ids': [parent.actions[-1].target_id], 'start_s': 600., 'end_s': end}]},
        'window_s': [1260., 4200.], 'goal_ids': ['fixed-future']}


def test_native_gds_moves_future_scan_after_outage_and_preserves_frozen_prefix(context):
    parent, _, twin = context
    parent.goals.get('fixed-future').windows[0].start_s = 1260.
    parent.actions[-1].start_s = 1800.
    parent = check_schedule(parent, dynamics=True, spacecraft_twin=twin)
    before = parent.to_dict()
    result = repair_case(parent, craft_registry(twin), case(parent))
    require_checked(result)
    assert next(a.start_s for a in result.actions if a.goal_id == 'fixed-future') >= 2400.
    assert result.actions[0].to_dict() == parent.actions[0].to_dict()
    assert result.blocks[0].node.to_dict() == parent.blocks[0].node.to_dict()
    assert result.blocks[0].configuration_revalidation
    assert parent.to_dict() == before
    receipt = result.diagnostics['recovery']
    assert receipt['state_samples'] == parent.state_trace and receipt['history'] == 'full-prefix-replay'
    assert any(p.actions and p.actions[0].name == parent.actions[0].name for p in twin.calls)


def test_permanently_unavailable_required_scan_is_not_confirmed_by_physical_only_twin(context):
    parent, _, twin = context
    result = repair_case(parent, craft_registry(twin), case(parent, end=4200.))
    assert result.status != 'FEASIBLE'
    assert result.diagnostics['recovery']['outcome'] == 'unconfirmed'


def test_recovery_requires_exact_state_and_refuses_rewriting_history(context):
    parent, _, twin = context
    registry, config = craft_registry(twin), case(parent)
    config['event']['at_s'] = 601.
    config['event']['failures'][0]['start_s'] = 601.
    with pytest.raises(PlannerError, match='EVENT_STATE_UNAVAILABLE'):
        repair_case(parent, registry, config)
    config['event']['at_s'] = 600.
    config['event']['failures'][0]['start_s'] = 599.
    with pytest.raises(PlannerError, match='RECOVERY_EVENT_INVALID'):
        repair_case(parent, registry, config)


def test_fifo_loss_before_failure_is_not_recreated_by_full_prefix_replay():
    from spacecraft.test_spacecraft_resource_contracts import schedule
    from spacecraft.test_spacecraft_data_failures import recording
    from spacecraft.test_spacecraft_data_failures import fault
    from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
    plan = schedule()
    plan.actions = [recording('past', 0., 2.), recording('future', 2., 6.)]
    apply_failures(plan, [fault(at=4., group_indices=[0])])
    plan.scenario.config['recovery_data_requirements'] = {'at_s': 2., 'goal_ids': ['future']}
    _, _, final = spacecraft_resource_trace(plan)
    run = TwinRunResult(name='fixture', schedule=plan, success=True,
        final_state={'resources': final}, feedback=DynamicConstraintFeedback(name='feedback'))
    errors = spacecraft_recovery.data_violations(run)
    assert [v.activity_ids for v in errors] == [['future']]
    assert any(loss['action_id'] == 'past' for loss in final['data_loss_intervals'])
    assert run.success  # Научная потеря не подменяет физическое исполнение команд.
    del plan.scenario.config['recovery_data_requirements']
    assert not spacecraft_recovery.data_violations(run)


def test_event_preparation_does_not_clone_parent_telemetry(context):
    class Uncopied(dict):
        def __deepcopy__(self, memo):
            raise AssertionError('Чужой отсчёт не нужен новому кандидату')
    parent, _, _ = context
    parent.state_trace.append(Uncopied(time_s=1., table='fixture'))
    options = case(parent)
    draft, receipt = spacecraft_recovery.prepare(parent, **options)
    assert draft.state_trace == [] and len(receipt['state_samples']) == 1


def test_msb_task_and_assessment_dispatch_reuse_generic_operations(context):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.fidelity import assess_configuration
    from mission_planner.domain import MissionProject
    parent, _, twin = context
    project = MissionProject(name='recovery'); project.add_item(parent)
    planner = MissionPlanner(project, registry=craft_registry(twin))
    result = planner.run_task(parent, task='recover_schedule', **case(parent))
    require_checked(result)
    assert 'recover_schedule' not in planner.describe_operations()
    assert 'recover_schedule' in planner.registry.describe_tasks()
    assert project.get_item(result.name).diagnostics['recovery']['outcome'] == 'confirmed'
    plan, laboratory_registry, config = laboratory()
    registry = default_registry()
    registry.engines.update(laboratory_registry.engines)
    report = assess_configuration(plan, registry, {'configuration': config})
    assert report['science_loss.delay.cvar'] == pytest.approx(2000.)
    from mission_planner.domain.configuration_help import configuration_help
    help_rows = configuration_help()['entries']
    assert any(row['owner'] == 'task:recover_schedule' and row['path'] == ['event', 'failures', '*', 'group_indices'] for row in help_rows)


def test_later_hardware_fault_retains_prior_failure_and_fifo_history():
    from spacecraft.test_spacecraft_resource_contracts import schedule
    from spacecraft.test_spacecraft_data_failures import recording
    from spacecraft.test_spacecraft_data_failures import fault
    from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
    plan = schedule(); plan.actions = [recording('scan', 0., 6., ('GP4',))]
    apply_failures(plan, [fault('one_receiver_group_failure', at=2., band='GP4')])
    plan.scenario.config['past_until_s'] = 4.
    apply_failures(plan, [fault(at=4., group_indices=[0])])
    _, _, final = spacecraft_resource_trace(plan)
    assert len(plan.scenario.config['hardware_failures']) == 2
    assert final['storage_lost_buffered_bytes'][0] == 4.
    assert final['storage_lost_unwritten_bytes'][0] == 0.  # Приёмник уже отключён.
    assert any(row['reason'] == 'receiver_powered_off' for row in final['data_loss_intervals'])


@pytest.mark.parametrize('optional', [False, True])
def test_native_repair_after_receiver_failure_uses_actual_short_resource_balance(optional):
    """20 s, реальный C++ баланс/GDS; только ориентация задаётся тестовым oracle."""
    from spacecraft.test_spacecraft_scheduler import intent
    from spacecraft.test_spacecraft_scheduler import ReplayFixture
    from spacecraft.test_spacecraft_resource_contracts import schedule as resource_plan
    from mission_planner.domain import Goals
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
    source = intent()
    source.scenario.profile.observation = 'single_dish'
    source.scenario.profile.science = 'single_dish_completion'
    resources = resource_plan().scenario.config['resources']
    for key in ('base_power_w', 'solar_generation_w'):
        resources[key][0]['end_s'] = 20.
    source.scenario.config['resources'] = resources
    goal = source.goals.get('obs-0').clone()
    source.goals = Goals(name='goals'); source.goals.add(goal)
    goal = source.goals.get('obs-0')
    goal.optional = optional
    goal.parameters.update(bands=['GP4'], recording_streams=[{'band': 'GP4', 'sample_rate_hz': 8.,
        'bits_per_sample': 2, 'streams': 1, 'representation': 'real', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}])

    class ResourceTwin(ReplayFixture):
        SCENARIOS = ('spacecraft',)
        def __init__(self):
            super().__init__()
            self.spec = engine_spec(type(self), 'twin', 'soap')
        def simulate_nominal(self, plan, seed):
            result = super().simulate_nominal(plan, seed)
            errors, rows, final = spacecraft_resource_trace(plan)
            result.final_state['resources'] = final
            result.telemetry = rows
            result.feedback.violations.extend(errors)
            result.success = result.success and not errors
            return result

    twin = ResourceTwin()
    parent = GdsScheduler(spacecraft_twin=twin).plan(source)
    require_checked(parent)
    # При optional исходное наблюдение явно присутствует, иначе нечего терять.
    assert any(a.goal_id == goal.name for a in parent.actions)
    options = {'event': {'at_s': 2., 'failures': [{'type': 'one_receiver_group_failure', 'band': 'GP4', 'at_s': 2.,
        'load_w': [{'start_s': 0., 'end_s': 20., 'value': 100.}]}]}, 'window_s': [2., 20.], 'goal_ids': [goal.name]}
    result = repair_case(parent, craft_registry(twin), options)
    if optional:
        require_checked(result)
        assert not any(a.goal_id == goal.name for a in result.actions)
        assert goal.name in {g.name for g in result.goals.get_items()}
    else:
        assert result.status != 'FEASIBLE'
