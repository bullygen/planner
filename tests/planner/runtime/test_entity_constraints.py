"""MSB field rules, atomic writes and stable identities across storage."""


import pytest
from msb_arch import (
    ConstraintError,
    ValidationError,
)

from planner import domain as d
from planner.storage.local_project_store import ProjectStore


@pytest.fixture(scope='module')
def current_project():
    profile = d.EngineProfile(name='profile')
    scene = d.ModelSnapshot(name='scene', domain='laboratory', epoch_utc='2026-01-01T00:00:00Z',
                               horizon_s=10., time_quantum_s=1., profile=profile)
    goals = d.Goals(name='goals')
    goals.add(d.ObservationGoal(name='goal', target_id='sample', kind='measurement', duration_s=1.,
                                windows=[d.TimeWindow(name='window', start_s=0., end_s=10.)]))
    project = d.MissionProject(name='laboratory')
    project.add_item(d.ExperimentIntent(name='intent', snapshot=scene, goals=goals))
    project.add_item(d.SimulatorResultEnvelope(name='result', simulator='laboratory',
                     status='UNKNOWN', run_id='measurement', final_state={'measurement': None}))
    project.add_item(d.JobEnvelope(name='job', project_id=project.name, owner='tester',
        operation='inspect', execution_kind='worker', project_fingerprint=project.fingerprint(), engine_digest='d'*64,
        input_project=d.ArtifactRef(name='input', sha256='a'*64, size_bytes=1),
        operation_contract={'id': 'inspect', 'schema_id': 'inspect-1.0', 'contract_version': '1.0',
                            'provider_id': 'test', 'provider_version': '1.0', 'descriptor_sha256': 'b'*64}))
    return project


@pytest.fixture(scope='module')
def samples(current_project):
    intent = current_project.get_item('intent')
    return {
        d.TimeWindow: intent.goals.get('goal').windows[0],
        d.ArtifactRef: current_project.get_item('job').input_project,
        d.ModelSnapshot: intent.snapshot,
        d.ObservationGoal: intent.goals.get('goal'),
        d.Action: d.Action(name='scan', goal_id='goal', kind='measurement', target_id='sample', start_s=0., duration_s=1.),
        d.PlanNode: d.PlanNode(name='node', level='block'),
        d.BlockPlacement: d.BlockPlacement(name='placed', node=d.PlanNode(name='node', level='block'),
                                           start_s=0., action_map={}, goal_map={}),
        d.SimulatorResultEnvelope: current_project.get_item('result'),
    }


@pytest.mark.parametrize('cls,field', [(d.TimeWindow, 'start_s'), (d.ArtifactRef, 'size_bytes'),
    (d.ModelSnapshot, 'horizon_s'), (d.ModelSnapshot, 'time_quantum_s'),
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


def test_project_fingerprint_types_unknowns_and_worker_identity_survive(current_project, tmp_path):
    original = current_project.to_dict()
    altered = current_project.get_item('intent').to_dict() | {'not_in_contract': 1}
    with pytest.raises((TypeError, ValueError)):
        d.ExperimentIntent.from_dict(altered)
    store = ProjectStore(tmp_path)
    store.create(current_project.name)
    store.save(current_project.name, current_project)
    restored = store.open(current_project.name)
    assert restored.to_dict() == original
    assert restored.fingerprint() == current_project.fingerprint()
    intent = restored.get_item('intent')
    assert type(intent.snapshot) is d.ModelSnapshot and intent.snapshot.domain == 'laboratory'
    assert type(intent.snapshot.profile) is d.EngineProfile
    assert type(intent.goals) is d.Goals
    assert type(intent.goals.get('goal').windows[0]) is d.TimeWindow
    result = restored.get_item('result')
    assert result.ok is False and result.status == 'UNKNOWN'
    assert result.duration_seconds is None and result.final_state['measurement'] is None
    job = restored.get_item('job')
    assert type(job.input_project) is d.ArtifactRef
    assert 'relative_path' not in job.input_project.to_dict()
    assert job.to_dict().keys().isdisjoint({'job_id', 'idempotency_key'})
    assert job.content_key() == current_project.get_item('job').content_key()


def test_required_constraints_are_inherited_alongside_domain_invariants():
    class TaggedWindow(d.TimeWindow):
        tag: str = 'sample'

    window = TaggedWindow(name='window', start_s=0., end_s=10.)
    with pytest.raises(ConstraintError):
        window.start_s = None
    with pytest.raises(ValidationError):
        window.set({'start_s': 10., 'end_s': 9.})
    assert (window.start_s, window.end_s, window.tag) == (0., 10., 'sample')
