"""MSB 3.3 field rules, atomic writes and compatibility with a real 3.1.2 save."""

import json
from pathlib import Path
from typing import Annotated, get_args, get_origin, get_type_hints

import pytest
from msb_arch import (
    BaseEntity,
    ConstraintError,
    NonEmpty,
    NonNegative,
    NotNone,
    ValidationError,
)

from mission_planner import domain as d
from mission_planner.storage.local_project_store import ProjectStore


@pytest.fixture(scope='module')
def legacy():
    # Written by the pre-migration models with the released msb_arch==3.1.2.
    return json.loads((Path(__file__).parents[1] / 'fixtures/msb_3_1_2_project.json').read_text())


@pytest.fixture(scope='module')
def samples(legacy):
    project = d.MissionProject.from_dict(legacy['project'])
    intent, schedule = project.get_item('intent'), project.get_item('schedule')
    reference = project.get_item('data').artifacts['input']
    node = d.PlanNode(name='node', level='block')
    allocation = d.MissionAllocation(name='allocation', intent=intent, windows=[])
    values = {
        'TimeWindow': {'start_s': 0., 'end_s': 10.},
        'ArtifactRef': {'relative_path': 'artifacts/empty', 'sha256': 'a' * 64, 'size_bytes': 0},
        'EngineSpec': {'kind': 'scheduler', 'plugin_id': 'test', 'plugin_version': '1.0', 'implementation_digest': 'b' * 64},
        'ScenarioSnapshot': {'scenario': 'laboratory', 'epoch_utc': '2026-01-01T00:00:00Z',
            'horizon_s': 10., 'time_quantum_s': 1., 'profile': d.EngineProfile(name='profile')},
        'ObservationGoal': {'target_id': 'sample', 'kind': 'measurement', 'duration_s': 1.},
        'ConstraintSpec': {'kind': 'hard', 'expression': {}},
        'RoutineDefinition': {'kind': 'measurement'},
        'ExperimentIntent': {'scenario': intent.scenario, 'goals': intent.goals},
        'Action': {'goal_id': 'goal', 'kind': 'measurement', 'target_id': 'sample', 'start_s': 0., 'duration_s': 1.},
        'Violation': {'code': 'UNKNOWN', 'message': 'No measurement'},
        'ScheduleCandidate': {'scenario': intent.scenario, 'goals': intent.goals},
        'PlanNode': {'level': 'block'},
        'BlockPlacement': {'node': node, 'start_s': 0., 'action_map': {}, 'goal_map': {}},
        'TwinRunResult': {'schedule': schedule, 'success': False, 'feedback': d.DynamicConstraintFeedback(name='feedback')},
        'SyntheticDataset': {'scenario': intent.scenario, 'schedule_hash': schedule.fingerprint()},
        'PlanEvaluation': {'schedule': schedule, 'feasible': False},
        'PipelineDefinition': {'profile': intent.scenario.profile},
        'OptimizationResult': {'mode': 'pareto'},
        'EnsembleResult': {'schedule_hash': schedule.fingerprint()},
        'RunManifest': {'project_fingerprint': project.fingerprint(), 'scenario_hash': intent.scenario.fingerprint(),
            'started_at': '2026-01-01T00:00:00Z'},
        'ScenarioGeneratorConfig': {'config': {}},
        'TeacherPlans': {'instances_ref': reference},
        'BenchmarkRun': {'model_hash': 'model', 'dataset_hash': 'dataset'},
        'DataProduct': {'format_id': 'readings-1.0'},
        'CandidateSearchResult': {'intent': intent, 'format_id': 'candidates-1.0'},
        'MissionAllocation': {'intent': intent, 'windows': []},
        'MissionProgress': {'allocation': allocation},
        'SimulatorRequestEnvelope': {'request_id': 'request', 'simulator': 'laboratory', 'operation': 'measure'},
        'SimulatorResultEnvelope': {'simulator': 'laboratory', 'ok': False, 'status': 'UNKNOWN', 'run_id': 'run'},
    }
    result = {d.JobEnvelope: project.get_item('job')}
    for cls in d.DOMAIN_TYPES:
        if issubclass(cls, BaseEntity) and cls not in result:
            result[cls] = cls(name=cls.__name__.lower(), **values.get(cls.__name__, {}))
    return result


REQUIRED = [(cls, name) for cls in d.DOMAIN_TYPES if issubclass(cls, BaseEntity)
            for name, annotation in get_type_hints(cls, include_extras=True).items()
            if get_origin(annotation) is Annotated
            and any(isinstance(rule, NotNone) for rule in get_args(annotation)[1:])]


@pytest.mark.parametrize('cls,field', REQUIRED, ids=[f'{cls.__name__}.{field}' for cls, field in REQUIRED])
def test_required_values_on_construction_restore_and_atomic_writes(samples, cls, field):
    entity = samples[cls].clone()
    before, fingerprint = entity.to_dict(), entity.fingerprint()
    kwargs = {name: getattr(entity, name) for name in get_type_hints(cls) if not name.startswith('_')}
    kwargs['name'] = entity.name
    with pytest.raises(ConstraintError):
        cls(**(kwargs | {field: None}))
    with pytest.raises(ConstraintError):
        cls.from_dict(before | {field: None})
    for write in (lambda: setattr(entity, field, None),
                  lambda: entity.set({'provenance': {'attempt': 'rejected'}, field: None})):
        with pytest.raises(ConstraintError):
            write()
        assert entity.to_dict() == before
        assert entity.fingerprint() == fingerprint

    # Required defaults are still allowed; an explicit None never means "use default".
    without_field = {key: value for key, value in kwargs.items() if key != field}
    without_saved_field = {key: value for key, value in before.items() if key != field}
    defaults = {(d.ScenarioSnapshot, 'config'): {}, (d.ObservationGoal, 'priority'): 1., (d.PlanNode, 'offset_s'): 0.}
    if (cls, field) in defaults:
        assert getattr(cls(**without_field), field) == defaults[cls, field]
        assert getattr(cls.from_dict(without_saved_field), field) == defaults[cls, field]
    else:
        with pytest.raises(ConstraintError):
            cls(**without_field)
        with pytest.raises(ConstraintError):
            cls.from_dict(without_saved_field)


@pytest.mark.parametrize('cls', [cls for cls in d.DOMAIN_TYPES if issubclass(cls, BaseEntity)])
def test_all_entity_types_round_trip_with_nested_types_and_independent_metadata(samples, cls):
    entity = samples[cls]
    restored = cls.from_dict(json.loads(json.dumps(entity.to_dict())))
    assert restored.to_dict() == entity.to_dict()
    assert restored.fingerprint() == entity.fingerprint()
    restored.provenance['test'] = 'independent'
    assert 'test' not in entity.provenance
    assert restored.payload_refs is not entity.payload_refs


@pytest.mark.parametrize('cls,field', [(d.TimeWindow, 'start_s'), (d.ArtifactRef, 'size_bytes'),
    (d.ScenarioSnapshot, 'horizon_s'), (d.ScenarioSnapshot, 'time_quantum_s'),
    (d.ObservationGoal, 'duration_s'), (d.ObservationGoal, 'priority'), (d.Action, 'start_s'),
    (d.Action, 'duration_s'), (d.PlanNode, 'offset_s'), (d.BlockPlacement, 'start_s'),
    (d.SimulatorResultEnvelope, 'duration_seconds')])
def test_numeric_rules_reject_invalid_values_and_preserve_state(samples, cls, field):
    entity = samples[cls].clone()
    before = entity.to_dict()
    invalid = [-1] if field == 'size_bytes' else [-1., float('nan'), float('inf'), float('-inf')]
    if field in {'duration_s', 'horizon_s', 'time_quantum_s'}:
        invalid.append(0.)
    for value in invalid:
        with pytest.raises(ValidationError):
            entity.set({field: value})
        with pytest.raises(ValidationError):
            cls.from_dict(before | {field: value})
        assert entity.to_dict() == before


NONEMPTY = [(cls, name) for cls in d.DOMAIN_TYPES if issubclass(cls, BaseEntity)
            for name, annotation in get_type_hints(cls, include_extras=True).items()
            if get_origin(annotation) is Annotated
            and any(isinstance(rule, NonEmpty) for rule in get_args(annotation)[1:])]


@pytest.mark.parametrize('cls,field', NONEMPTY)
def test_blank_identifiers_use_library_constraints(samples, cls, field):
    entity = samples[cls].clone()
    before = entity.to_dict()
    for value in ('', ' \t\n'):
        with pytest.raises(ConstraintError):
            entity.set({field: value})
        with pytest.raises(ConstraintError):
            cls.from_dict(before | {field: value})
        assert entity.to_dict() == before


def test_old_project_fingerprint_types_unknowns_and_worker_identity_survive(legacy, tmp_path):
    project = d.MissionProject.from_dict(legacy['project'])
    assert legacy['msb_version'] == '3.1.2'
    assert project.to_dict() == legacy['project']
    assert project.fingerprint() == legacy['fingerprint']
    store = ProjectStore(tmp_path)
    store.create(project.name)
    store.save(project.name, project)
    restored = store.open(project.name)
    assert restored.to_dict() == legacy['project']
    assert restored.fingerprint() == legacy['fingerprint']
    intent = restored.get_item('intent')
    assert type(intent.scenario) is d.ScenarioSnapshot
    assert type(intent.scenario.profile) is d.EngineProfile
    assert type(intent.goals) is d.Goals
    assert type(intent.goals.get('goal').windows[0]) is d.TimeWindow
    result = restored.get_item('result')
    assert result.ok is False and result.status == 'UNKNOWN'
    assert result.duration_seconds is None and result.final_state['measurement'] is None
    job = restored.get_item('job')
    assert type(job.input_project) is d.ArtifactRef
    assert job.content_key() == job.idempotency_key


def test_custom_base_entity_needs_no_aps_validation_superclass():
    class Product(BaseEntity):
        sku: Annotated[str, NotNone(), NonEmpty()]
        quantity: Annotated[int, NotNone(), NonNegative()] = 0

    product = Product(name='product', sku='sample')
    assert product.quantity == 0
    with pytest.raises(ConstraintError):
        product.quantity = None
    assert Product.from_dict(product.to_dict()).quantity == 0


def test_required_constraints_are_inherited_alongside_domain_invariants():
    class TaggedWindow(d.TimeWindow):
        tag: str = 'sample'

    window = TaggedWindow(name='window', start_s=0., end_s=10.)
    with pytest.raises(ConstraintError):
        window.start_s = None
    with pytest.raises(ValidationError):
        window.set({'start_s': 10., 'end_s': 9.})
    assert (window.start_s, window.end_s, window.tag) == (0., 10., 'sample')
