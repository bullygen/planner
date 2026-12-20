"""Read verified trajectories and comparison cases from a planner training project."""
from copy import deepcopy
from dataclasses import dataclass
import json
import math

from planner.client.project_inputs import version_changes
from planner.domain import ArtifactRef, BenchmarkRun, DatasetManifest
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
from planner.storage.local_project_store import digest


@dataclass
class Episode:
    """One indexed run together with its verified plan, instance and physical evaluation."""
    sample: dict
    evidence: dict
    plan: dict
    instance: dict

    @property
    def name(self):
        return self.sample['episode_id']

    @property
    def status(self):
        if not self.sample.get('evaluation_ref'):
            return 'NO_EVALUATION'
        return self.evidence.get('status')

    @property
    def executed(self):
        result = self.sample['simulation_success']
        if result is self.evidence.get('simulation_success') and self.evidence.get('execution_ref'):
            return result
        return None

    def metric(self, name, *, unit):
        value = (self.evidence.get('objectives') or {}).get(name)
        if (type(value) in (int, float) and math.isfinite(value)
                and self.evidence['objective_units'].get(name) == unit):
            return value
        return None

    def trajectory(self, encode):
        """Apply the external provider's encoder to the verified actions and retain their origins."""
        return {**encode(restore_intent(self.instance), self.plan['actions']),
                'episode_id': self.name, 'instance_id': self.sample['instance_id'], 'family_id': self.sample['family_id'],
                'split': self.sample['split'], 'simulation_success': self.executed,
                'plan_sha256': self.sample['plan_ref']['sha256'], 'evaluation_sha256': self.sample['evaluation_ref']['sha256'],
                'execution_sha256': self.evidence['execution_ref']['sha256']}


class TrainingArchive:
    """Read one existing project's data through its artifact store."""

    def __init__(self, store, project):
        self.store = store
        self.project = project

    def dataset_and_comparison(self):
        """Select the single dataset and its matching comparison in this study."""
        items = self.project.get_items()
        datasets = [item for item in items if isinstance(item, DatasetManifest)]
        if len(datasets) != 1:
            raise PlannerError('INPUTS_REQUIRED',
                f'Укажите завершённый проект с одним набором обучающих данных. В «{self.project.name}» найдено {len(datasets)}.')
        dataset = datasets[0]
        comparisons = [item for item in items if isinstance(item, BenchmarkRun)
                       and item.dataset_hash == dataset.manifest.get('dataset_id')]
        if len(comparisons) != 1:
            raise PlannerError('INPUTS_REQUIRED',
                f'Укажите проект с одним завершённым сравнением для этого набора. В «{self.project.name}» найдено {len(comparisons)}.')
        return dataset, comparisons[0]

    def _read(self, reference):
        return json.loads(self.store.read_artifact(self.project.name, ArtifactRef.from_dict(reference)))

    def episode_index(self, dataset):
        indices = [ref for ref in dataset.artifacts if ref.role == 'episodes-index']
        if len(indices) != 1:
            raise PlannerError('ARCHIVE_EPISODE_INDEX_INVALID', 'В манифесте нужна одна ссылка episodes-index')
        return indices[0]

    def episodes(self, dataset, *, split):
        seen = set()
        index = self.episode_index(dataset)
        with self.store.artifact_path(self.project.name, index).open() as stream:
            for line in stream:
                row = json.loads(line)
                if row['split'] != split:
                    continue
                sample = self._read(row['reference'])
                name = sample['episode_id']
                family = sample['family_id']
                if (dataset.manifest['family_splits'].get(family) != split or sample['split'] != split
                        or sample['instance_id'] != row['instance_id'] or name != row['episode_id'] or name in seen):
                    raise PlannerError('ARCHIVE_EPISODE_FAMILY_MISMATCH', f'Нарушена привязка эпизода «{name}» к семейству «{family}»')
                seen.add(name)
                if not sample['evaluation_ref']:
                    yield Episode(sample, {}, {}, {})
                    continue
                evidence = self._read(sample['evaluation_ref'])
                plan = self._read(sample['plan_ref'])
                instance = self._read(sample['instance_ref'])
                if (evidence['provenance']['plan_ref'] != sample['plan_ref'] or plan['instance_ref'] != sample['instance_ref']
                        or instance['instance_id'] != sample['instance_id'] or instance['split'] != split
                        or instance['instance_family_id'] != family or plan['plan_id'] != name):
                    raise PlannerError('ARCHIVE_EVALUATION_MISMATCH', f'План, исходные условия и оценка эпизода «{name}» расходятся')
                if evidence.get('execution_ref'):
                    execution = self._read(evidence['execution_ref'])
                    if execution['success'] is not evidence['simulation_success']:
                        raise PlannerError('ARCHIVE_LABEL_MISMATCH', f'Метка эпизода «{name}» расходится с физическим исполнением')
                yield Episode(sample, evidence, plan, instance)

    def comparison_cases(self, benchmark, *, splits):
        """Restore each selected benchmark case with its saved predictions and GDS outcome."""
        cases = []
        base = None
        for row in benchmark.to_dict()['records']:
            instance = self._read(row['instance_ref'])
            if (row['split'] not in splits or row['instance_id'] != instance['instance_id']
                    or row['family_id'] != instance['instance_family_id'] or row['split'] != instance['split']):
                raise PlannerError('ARCHIVE_HOLDOUT_REQUIRED', 'Проверка требует отдельного контрольного семейства')
            plan_ref = row['learned']['plan_ref']
            original = self._read(plan_ref)
            native = restore_intent(instance).to_dict()
            if (_domain_identity(original['snapshot']) != _domain_identity(native['snapshot'])
                    or original['goals'] != native['goals'] or original['blocks'] != native['blocks']):
                raise PlannerError('ARCHIVE_CONTROL_PLAN_MISMATCH', f'План сравнения расходится с контрольным сеансом «{row["instance_id"]}»')
            if base is None:
                base = native
            choice = {key: original[key] for key in ('actions', 'status', 'violations', 'name')}
            search = row['learned'].get('search') or {}
            fields = ('structural_feasible', 'simulation_success', 'objectives')
            cases.append({**{key: row[key] for key in ('instance_id', 'family_id', 'split', 'seed')},
                          'intent_changes': version_changes(base, native), 'intent_sha256': digest(native),
                          'graph_choice': choice, 'choice_sha256': digest(choice), 'graph_plan_sha256': plan_ref['sha256'],
                          'graph_outcome': {**{key: row['learned'].get(key) for key in fields},
                                            'search': {key: search[key] for key in ('model_id', 'mode', 'fallback', 'repair_calls') if key in search}},
                          'gds_outcome': {key: row['gds'].get(key) for key in fields}})
        return {'base_intent': base, 'cases': cases, 'graph_weights_sha256': benchmark.model_hash,
                'dataset_id': benchmark.dataset_hash}


def _domain_identity(scene):
    # GDS stores an empty list of locks even for an unlocked source.
    value = deepcopy(scene)
    value['config'].setdefault('locked_actions', [])
    return digest(value)
