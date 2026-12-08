"""Подключаемый учитель: готовые планы, metadata и кэш; никаких настоящих solver."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from planner.domain import Action, ScheduleCandidate, TrainingInstances
from planner.errors import PlannerError
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from planner.plugins.training.graph_transformer.data.production import (
    perturb_plans,
    restore_plan,
    solve_teacher,
)

from planner.plugins.training.graph_transformer.environment.teachers import prepare_teacher
from tests.planner.training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain, input_factory


class ReadyTeacher:
    """Два заранее заданных слота; версия/настройки меняются только тестом."""

    def __init__(self, spec):
        self.spec, self.calls, self.variant = spec.clone(), [], 'first'

    def provenance_inputs(self):
        return {'variant': self.variant}

    def plan(self, intent):
        self.calls.append(intent.to_dict())
        actions = [Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                          start_s=float(index), duration_s=goal.duration_s)
                   for index, goal in enumerate(intent.goals.get_items())]
        return ScheduleCandidate(name='ready', scenario=intent.scenario.clone(), goals=intent.goals.clone(),
                                 actions=actions, status='FEASIBLE')

    def check(self, schedule, *, twin, revalidate_block_configuration=False):
        raise AssertionError('The prepared teacher fixture must not recheck a saved L3 result')

    def repair(self, schedule, feedback, **options):
        raise AssertionError('The prepared teacher fixture must not repair a saved L3 result')


@pytest.fixture
def teacher_fixture(input_factory, monkeypatch):
    from planner.plugins.training.graph_transformer.data import production as dataset
    planner, make = input_factory
    intent, record = make()
    engine = ReadyTeacher(planner.registry.get('scheduler', 'fixture-scheduler').spec)
    planner.registry.engines['scheduler', 'fixture-scheduler'] = engine
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixed': 'to-test-teacher-cache-key'})
    def instances(value=record):
        ref = publish_json(planner, 'training-instance', value)
        index, _ = publish_records(planner, 'instances-index', [{'instance_id': value['instance_id'],
            'family_id': value['instance_family_id'], 'split': value['split'], 'reference': ref.to_dict()}])
        return TrainingInstances(name='ready-inputs', artifacts=[index])
    return NS(planner=planner, intent=intent, record=record, engine=engine, instances=instances)


def plan_records(planner, teachers):
    return [read_json(planner, row['reference']) for row in iter_records(planner, by_role(teachers, 'plans-index'))]


def test_msb_teacher_uses_plugin_and_keeps_all_restarts_without_l3(teacher_fixture):
    data = teacher_fixture
    original = deepcopy(data.intent.to_dict())
    teachers = data.planner.solve_teacher(data.instances(), restarts=3)
    plans = plan_records(data.planner, teachers)
    assert [row['seed'] for row in plans] == [42, 43, 44]
    assert len(data.engine.calls) == 3
    assert {row['generator_id'] for row in plans} == {'REFERENCE_SOLVER'}
    assert all(row['generator']['plugin_id'] == 'fixture-scheduler' for row in plans)
    assert [row['generator_parameters']['restart'] for row in plans] == [0, 1, 2]
    assert all(row['label_scope'] == 'structural_only' for row in plans)
    assert all('gds' not in row['generator_parameters'] for row in plans)
    assert data.intent.to_dict() == original
    assert all(call['scenario']['config'] == original['scenario']['config'] for call in data.engine.calls)
    assert all(row['teacher_provenance']['engine_inputs'] == {'variant': 'first'} for row in plans)
    assert any('solve_teacher' in str(row) for row in data.planner.journal.entries)


@pytest.mark.parametrize('change', ['engine_version', 'engine_input', 'adapter_version', 'adapter_input',
                                   'adapter_parameters', 'input_blob'])
def test_resume_reuses_only_same_teacher_and_immutable_input(teacher_fixture, monkeypatch, change):
    data = teacher_fixture
    source = data.instances()
    first = solve_teacher(data.planner, source, restarts=2)
    assert len(data.engine.calls) == 2
    assert solve_teacher(data.planner, source, restarts=2).to_dict() == first.to_dict()
    assert len(data.engine.calls) == 2
    if change == 'engine_version': data.engine.spec.plugin_version = '2'
    elif change == 'engine_input': data.engine.variant = 'second'
    elif change == 'adapter_version': monkeypatch.setattr(LaboratoryDomain, 'VERSION', '2')
    elif change == 'adapter_input': monkeypatch.setattr(LaboratoryDomain, 'provenance_inputs', lambda self: {'setting': 2}, raising=False)
    elif change == 'adapter_parameters':
        original = LaboratoryDomain.teacher
        def changed(self, *args, **kwargs):
            item = original(self, *args, **kwargs)
            return replace(item, parameters={**item.parameters, 'custom_iterations': 19})
        monkeypatch.setattr(LaboratoryDomain, 'teacher', changed)
    else:
        altered = deepcopy(data.record)
        altered['sampled_parameters'] = [{'path': ['fixture'], 'value': 19}]
        source = data.instances(altered)  # тот же ID, иной immutable file
    second = solve_teacher(data.planner, source, restarts=2)
    assert len(data.engine.calls) == 4
    assert {row['plan_id'] for row in plan_records(data.planner, first)}.isdisjoint(
        row['plan_id'] for row in plan_records(data.planner, second))


@pytest.mark.parametrize('damage', ['physical_input', 'seed', 'scope', 'generator', 'parameters', 'engine_kind', 'engine_scenario'])
def test_bad_adapter_contract_is_rejected_before_solver(teacher_fixture, monkeypatch, damage):
    data = teacher_fixture
    original = LaboratoryDomain.teacher
    def bad(self, planner, intent, **kwargs):
        result = original(self, planner, intent, **kwargs)
        if damage == 'physical_input': result.intent.scenario.config['initial_temperature_k'] += 1
        elif damage == 'seed': result.intent.seed += 1
        elif damage == 'scope': result = replace(result, label_scope='physical')
        elif damage == 'generator': result = replace(result, generator_id='invented')
        elif damage == 'parameters': result = replace(result, parameters={'bad': float('nan')})
        elif damage == 'engine_kind': result.engine.spec.kind = 'twin'
        else: result.engine.spec.scenarios = ['other']
        return result
    monkeypatch.setattr(LaboratoryDomain, 'teacher', bad)
    before = deepcopy(data.intent.to_dict())
    with pytest.raises(PlannerError, match='TEACHER_CONTRACT_INVALID'):
        solve_teacher(data.planner, data.instances(), restarts=2)
    assert not data.engine.calls and data.intent.to_dict() == before


@pytest.mark.parametrize('damage', ['type', 'scenario'])
def test_invalid_teacher_result_not_published_or_cached(teacher_fixture, monkeypatch, damage):
    data = teacher_fixture
    original = data.engine.plan
    def bad(intent):
        if damage == 'type': return {'status': 'FEASIBLE'}
        result = original(intent)
        result.scenario.scenario = 'other'
        return result
    monkeypatch.setattr(data.engine, 'plan', bad)
    with pytest.raises(PlannerError, match='TEACHER_CONTRACT_INVALID'):
        solve_teacher(data.planner, data.instances(), restarts=2)
    assert not list((data.planner.run_directory / 'teacher-checkpoints').glob('*.json'))


@pytest.mark.parametrize('restarts,physical', [(True, False), (2.5, False), (0, False), (2, 'false')])
def test_invalid_restart_and_physical_flag_rejected_before_teacher(teacher_fixture, restarts, physical):
    data = teacher_fixture
    with pytest.raises(PlannerError, match='TEACHER_CONFIG_INVALID'):
        solve_teacher(data.planner, data.instances(), restarts=restarts, physical_checks=physical)
    assert not data.engine.calls


def test_builtin_teacher_owns_gds_seed_handling_and_passes_requested_mode(teacher_fixture, monkeypatch):
    from planner.runtime.extensions import ApplicationPlugin
    from planner.plugins.scheduler.optimization import gds_adapter
    from planner.plugins.training.graph_transformer.environment.adapters import AntennaTrainingDomain
    data = teacher_fixture
    data.planner.registry.plugins = (ApplicationPlugin(name='builtin-fixture', training_domains={'laboratory': AntennaTrainingDomain()}),)
    modes = []
    def factory(*, physical_checks=True, spacecraft_twin=None):
        modes.append(physical_checks)
        if physical_checks:
            assert spacecraft_twin is data.planner.registry.resolve('twin', data.intent.scenario)
        return data.engine
    monkeypatch.setattr(gds_adapter, 'GdsScheduler', factory)
    data.intent.scenario.config['gds'] = {'seed': 999, 'iterations': 7}
    before = deepcopy(data.intent.to_dict())
    first, metadata = prepare_teacher(data.planner, data.intent, seed=17, physical_checks=False)
    second, physical = prepare_teacher(data.planner, data.intent, seed=18, restart=1, physical_checks=True)
    assert modes == [False, True] and not data.engine.calls
    assert first.intent.scenario.config['gds'] == {'iterations': 7}
    assert metadata['generator_id'] == 'GDS' and physical['generator_id'] == 'GDS_RANDOM_RESTART'
    assert metadata['parameters']['gds'] == {'iterations': 7}
    assert second.label_scope == 'physical'
    assert data.intent.to_dict() == before


def test_custom_checker_handles_restore_and_perturbation_and_old_labels_are_dropped(teacher_fixture, monkeypatch):
    data = teacher_fixture
    teachers = solve_teacher(data.planner, data.instances(), restarts=2)
    original_check = LaboratoryDomain.check_plan
    seen = []
    def check(self, planner, schedule):
        seen.append(schedule.to_dict())
        return original_check(self, planner, schedule)
    monkeypatch.setattr(LaboratoryDomain, 'check_plan', check)
    rows = list(iter_records(data.planner, by_role(teachers, 'plans-index')))
    label = publish_json(data.planner, 'old-label', {'simulation_success': True})
    for row in rows:
        for key in ('evaluation_ref', 'execution_ref', 'l3_evaluation_ref'):
            row[key] = label.to_dict()
    index, _ = publish_records(data.planner, 'plans-index', rows)
    teachers.artifacts = [index]
    changed = perturb_plans(data.planner, teachers, per_plan=1, seed=2, move_slots=1)
    output = list(iter_records(data.planner, by_role(changed, 'plans-index')))
    assert len(seen) == 4 and len(output) == 4
    for index, row in enumerate(output):
        if index % 2 == 0:
            assert all(row[key] == label.to_dict() for key in ('evaluation_ref', 'execution_ref', 'l3_evaluation_ref'))
        else:
            assert not {'evaluation_ref', 'execution_ref', 'l3_evaluation_ref'} & row.keys()
            record = read_json(data.planner, row['reference'])
            assert record['generator_id'] == 'REFERENCE_SOLVER' and record['label_scope'] == 'structural_only'
            assert record['parent_plan_id'] == rows[index//2]['plan_id']
            restore_plan(data.planner, record)


@pytest.mark.parametrize('ood', [True, False])
def test_aggregation_uses_same_registered_teacher_and_preserves_metadata(teacher_fixture, monkeypatch, ood):
    from planner.plugins.training.graph_transformer.inference import engine as inference
    from planner.plugins.training.graph_transformer.workflow import aggregation
    data = teacher_fixture
    entry = NS(contract={'weights_sha256': 'a'*64, 'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking'],
                         'parameter_count': 1, 'regression_heads': []}, state='EXPERIMENTAL')
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: NS(contract=entry.contract,
        ood=lambda *args, **kwargs: {'detected': ood}))
    def forbidden(*args, **kwargs):
        pytest.fail('OOD fixture must not evaluate a neural model')
    monkeypatch.setattr(inference, 'value_prediction', forbidden if ood else lambda *args, **kwargs: {'metrics': {}})
    def proposals(*args, **kwargs):
        # Готовая отличающаяся последовательность, без forward/search модели.
        return ([{'actions': []}], {})
    monkeypatch.setattr(inference, 'decode_proposals', forbidden if ood else proposals)
    config = {'max_ensemble_parameters': 1, 'max_instances': 1, 'max_proposals_per_model': 1,
              'max_rollouts': 0, 'selection_priority': ['ood'], 'search': {}, 'seed': 7}
    output = aggregation.collect_model_plans(data.planner, data.instances(), [entry], config)
    plans = plan_records(data.planner, output)
    assert len(data.engine.calls) == 1 and len(plans) == (1 if ood else 2)
    record = plans[0]
    assert record['generator_id'] == 'REFERENCE_SOLVER'
    assert record['generator']['plugin_id'] == 'fixture-scheduler'
    assert record['teacher_provenance']['engine_inputs'] == {'variant': 'first'}
    assert record['generator_parameters'] == {'physical_checks': False, 'restart': 0}
    if not ood:
        assert plans[1]['generator_id'] == 'NEURAL_POLICY'
        assert plans[1]['generator']['model_hash'] == entry.contract['weights_sha256']
        assert plans[1]['generator_parameters'] == config
        assert plans[1]['teacher_provenance'] == record['teacher_provenance']
    assert output.configuration['dataset_aggregation'] == config
    assert not list(data.planner.run_directory.glob('active-selection-*.sqlite*'))

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency


def test_perturbations_of_physical_teacher_use_the_selected_twin(teacher_fixture, monkeypatch):
    data = teacher_fixture
    teachers = solve_teacher(data.planner, data.instances(), restarts=1, physical_checks=True)
    twin = data.planner.registry.resolve('twin', data.intent.scenario)
    checks = []

    def check(schedule, *, twin, revalidate_block_configuration=False):
        checks.append(twin)
        return LaboratoryDomain().check_plan(data.planner, schedule)

    monkeypatch.setattr(data.engine, 'check', check)
    changed = perturb_plans(data.planner, teachers, per_plan=1, seed=2, move_slots=1)
    original, alternative = plan_records(data.planner, changed)
    assert checks == [twin]
    assert original['label_scope'] == alternative['label_scope'] == 'physical'
