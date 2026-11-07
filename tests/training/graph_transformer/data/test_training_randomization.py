"""Training §19: явные seeds/выборки и CAS; четыре JSON-вызова без native физики."""

from copy import deepcopy

import numpy as np
from spacecraft.test_parameter_failures import craft

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ScheduleCandidate
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import iter_records, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.data.rollouts import BatchControl
from mission_planner.plugins.training.graph_transformer.metrics.rollout_records import RolloutRecorder
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.plugins.twin.uncertainty import assess_ensemble
from mission_planner.storage.local_project_store import ProjectStore


def boundary(tmp_path):
    """InputBoundary исполняет только получение подготовленного SOAP JSON."""
    plan, registry, config = craft()
    captured = []

    class InputBoundary:
        root = tmp_path/'soap'
        def run_sequence(self, payload, sequence, **kwargs):
            captured.append(deepcopy(payload))
            raise PlannerError('FIXTURE_NATIVE_BOUNDARY', 'Физика намеренно не запускается')

    registry.engines[('twin', 'soap')] = SoapTwin(simulator=InputBoundary())
    return plan, registry, config, captured


def test_training_receipts_preserve_soap_draws_seed_and_failed_rollout(tmp_path):
    plan, registry, config, captured = boundary(tmp_path)
    before = plan.to_dict()
    store = ProjectStore(tmp_path/'projects')
    planner = MissionPlanner(store.create('randomization'), registry=registry, artifact_store=store,
                             run_directory=tmp_path/'run')
    source_ref = publish_json(planner, 'source', {'scenario': plan.scenario.to_dict()}).to_dict()
    plan_ref = publish_json(planner, 'plan', plan).to_dict()
    recorder = RolloutRecorder(planner, {'instance_hash': source_ref['sha256'], 'instance_ref': source_ref,
        'plan_hash': schedule_hash(plan), 'plan_ref': plan_ref, 'seed': plan.scenario.seed},
        BatchControl(planner), split='train')
    with recorder:
        result = assess_ensemble(plan, registry, config, rollout_recorder=recorder)
    receipts = [read_json(planner, row['reference']) for row in iter_records(planner, recorder.reference)]
    assert len(captured) == recorder.count == recorder.twin_calls == len(receipts) == 4
    for sample, receipt, payload in zip(result['samples'], receipts, captured, strict=True):
        assert receipt['status'] == 'error' and receipt['simulation_success'] is None
        assert receipt['error']['code'] == 'FIXTURE_NATIVE_BOUNDARY'
        assert receipt['provenance']['seed'] == sample['seed']
        assert receipt['context']['protocol_seed'] == config['seed']
        assert receipt['context']['parameter_sampling'] == sample['parameter_sampling']
        assert receipt['provenance']['sampled_parameters'] == sample['changes']
        actual = ScheduleCandidate.from_dict(read_json(planner, receipt['provenance']['plan_ref']))
        assert schedule_hash(actual) == receipt['provenance']['plan_hash']
        assert actual.scenario.config['soap_payload']['spacecraft'] == payload['spacecraft']
        for change in sample['changes']:
            value = actual.scenario.config
            for key in change['path']:
                value = value[key]
            assert value == change['value']
        assert receipt['outputs'] == {}  # отказ границы не порождает физические labels
    assert plan.to_dict() == before


def test_saved_random_stream_reproduces_original_draw_and_common_numbers_across_plans(tmp_path):
    plan, registry, config, captured = boundary(tmp_path)
    before = deepcopy(config)
    cache = {}
    first = assess_ensemble(plan, registry, config, _sample_cache=cache)
    second = assess_ensemble(plan, registry, config, _sample_cache=cache)
    assert first['new_runs'] == 4 and second['new_runs'] == 0 and len(captured) == 4
    assert [r['changes'] for r in first['samples']] == [r['changes'] for r in second['samples']]
    assert [r['seed'] for r in first['samples']] == [r['seed'] for r in second['samples']]
    assert [r['parameter_sampling'] for r in first['samples'][:2]] == [None, None]
    for row in first['samples'][2:]:
        metadata = row['parameter_sampling']
        assert metadata['numpy_version'] == np.__version__
        assert metadata['distribution'] == 'standard_normal' and metadata['size'] == 2
        assert metadata['seed_sequence']['entropy'] == [config['seed'], 1, row['sample']]
        assert metadata['seed_sequence']['spawn_key'] == [0]
        rng = np.random.Generator(getattr(np.random, metadata['bit_generator'])(
            np.random.SeedSequence(**metadata['seed_sequence'])))
        # Контроль по прежнему алгоритму: изменение provenance не меняет выборки.
        old_parameter_seed, old_observation_seed = np.random.SeedSequence([config['seed'], 1, row['sample']]).spawn(2)
        numbers = rng.standard_normal(2)
        np.testing.assert_array_equal(numbers, np.random.default_rng(old_parameter_seed).standard_normal(2))
        from mission_planner.physics.statistics.statistics import gaussian_factor
        model = config['fault_strata'][1]['failures'][0]['parameters']
        means = np.array([model[0]['mean']/1000., model[1]['mean']])
        expected = means + numbers @ gaussian_factor(np.array([[1., 2.], [2., 4.]])).T
        np.testing.assert_array_equal([change['value'] for change in row['changes']], expected)
        assert row['seed'] == int(old_observation_seed.generate_state(1)[0])
    # Изменение только научного приоритета не меняет протокол случайных чисел.
    alternative = plan.clone(); alternative.goals.get_items()[0].priority += 1.
    from mission_planner.plugins.scheduler.checker import check_schedule
    alternative = check_schedule(alternative)
    changed = assess_ensemble(alternative, registry, config)
    assert [r['changes'] for r in changed['samples']] == [r['changes'] for r in first['samples']]
    assert [r['seed'] for r in changed['samples']] == [r['seed'] for r in first['samples']]
    assert config == before and len(captured) == 8


def test_seed_for_structural_rejection_does_not_claim_a_native_call(tmp_path, monkeypatch):
    from mission_planner.domain import Violation
    from mission_planner.plugins.twin import uncertainty
    plan, registry, config, captured = boundary(tmp_path)
    rejected = plan.clone()
    rejected.status = 'INFEASIBLE'
    rejected.violations = [Violation(name='given', code='LITERAL_STRUCTURAL_FAILURE', message='fixture')]
    monkeypatch.setattr(uncertainty, 'fault_variant', lambda *args, **kwargs: rejected)
    result = assess_ensemble(plan, registry, config)
    assert captured == []
    assert len(result['samples']) == 4 and result['twin_calls'] == 0
    assert all(type(row['seed']) is int and not row['twin_called'] for row in result['samples'])
    assert all(row['changes'] and row['parameter_sampling'] for row in result['samples'][2:])
