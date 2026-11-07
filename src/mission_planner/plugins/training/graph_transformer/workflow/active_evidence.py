"""Training §30: train-only история из immutable dataset episodes в SQLite.

Архив связывается с точным физическим входом, ошибки — с явно выбранным
instance/family. Никаких соседей по произвольной метрике или новых L3 вызовов.
"""

import json
import math
import re

from mission_planner.domain import DatasetManifest
from mission_planner.errors import PlannerError
from mission_planner.physics.units import metric_converter
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
from mission_planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
    read_instance,
    restore_intent,
)
from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_artifacts
from mission_planner.plugins.training.graph_transformer.data.production import (
    control_progress,
    physical_identity,
)
from mission_planner.plugins.training.graph_transformer.metrics.label_sources import validate_sources
from mission_planner.plugins.training.graph_transformer.workflow.active_criteria import (
    HypervolumeImprovement,
    prediction_value,
)
from mission_planner.storage.local_project_store import digest


class ActiveEvidence:
    """Один проход истории до весов; в RAM один episode и ограниченный архив q."""

    def __init__(self, planner, database, configuration, sources):
        self.planner, self.db, self.config, self.sources = planner, database, configuration, sources
        self.snapshots, self.stats = [], {'episodes_read': 0, 'heldout_skipped': 0, 'archive_points': 0,
                                        'instances_read': 0, 'comparison_records': 0, 'errors_over_threshold': 0}
        database.execute('PRAGMA cache_size=-1024')
        database.execute('PRAGMA temp_store=FILE')
        database.execute('CREATE TABLE evidence_inputs (sha TEXT PRIMARY KEY, physics TEXT, instance TEXT, family TEXT, split TEXT)')
        database.execute('CREATE TABLE evidence_members (dataset TEXT, sha TEXT, PRIMARY KEY(dataset,sha))')
        database.execute('CREATE TABLE evidence_partitions (kind TEXT, id TEXT, split TEXT, PRIMARY KEY(kind,id))')
        database.execute('CREATE TABLE evidence_episodes (sha TEXT PRIMARY KEY)')
        database.execute('CREATE TABLE evidence_front (physics TEXT, vector TEXT, reference TEXT, PRIMARY KEY(physics,vector))')
        database.execute('CREATE TABLE evidence_errors (physics TEXT, family TEXT, head TEXT, error REAL, reference TEXT, model TEXT)')
        for field in ('physics', 'family'):
            database.execute(f'CREATE INDEX evidence_errors_{field} ON evidence_errors({field})')
        specification = configuration.get('evidence')
        if specification is None:
            return
        datasets, declared, declared_inputs = [], 0, 0
        for name in specification['datasets']:
            value = planner.project.get_item(name)
            if not isinstance(value, DatasetManifest):
                raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'evidence требует сохранённый DatasetManifest', name=name)
            validate_dataset_artifacts(value)
            if any(row['dataset_id'] == value.manifest['dataset_id'] for row in self.snapshots):
                raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Один датасет выбран дважды')
            reference = by_role(value, 'dataset-manifest')
            if read_json(planner, reference) != value.manifest:
                raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Объект и сохранённый manifest различаются')
            declared += value.manifest['episode_count']
            declared_inputs += value.manifest['instance_count']
            if declared > specification['max_episodes'] or declared_inputs > specification['max_instances']:
                raise PlannerError('AGGREGATION_EVIDENCE_BUDGET', 'История превышает max_episodes/max_instances до загрузки моделей')
            self.snapshots.append({'name': name, 'dataset_id': value.manifest['dataset_id'], 'manifest_ref': reference.to_dict()})
            datasets.append(value)
        # Все входы нужны для проверки split; тела held-out episodes не нужны.
        for dataset in datasets:
            self._index_inputs(dataset, specification['max_instances'])
        for dataset in datasets:
            count = 0
            for row in iter_records(planner, by_role(dataset, 'episodes-index')):
                count += 1
                self.stats['episodes_read'] += 1
                if self.stats['episodes_read'] > specification['max_episodes']:
                    raise PlannerError('AGGREGATION_EVIDENCE_BUDGET', 'Фактический индекс истории превышает max_episodes')
                if row.get('split') not in ('train', 'validation', 'test', 'ood_test'):
                    raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Неверный split истории')
                if row['split'] != 'train':
                    # Даже тела held-out episodes не читаются и их labels не участвуют в отборе.
                    self.stats['heldout_skipped'] += 1
                    continue
                if not database.execute('INSERT OR IGNORE INTO evidence_episodes VALUES (?)',
                                        (row['reference']['sha256'],)).rowcount:
                    continue  # Один CAS episode мог входить в base и его aggregation.
                self._add(row, dataset.manifest)
                control_progress(planner, stage='active_learning_evidence', completed=self.stats['episodes_read'], total=declared)
            if count != dataset.manifest['episode_count']:
                raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Число строк истории не соответствует manifest')

    def _partition(self, physics, family, split):
        for kind, key in (('physics', physics), ('family', family)):
            previous = self.db.execute('SELECT split FROM evidence_partitions WHERE kind=? AND id=?', (kind, key)).fetchone()
            if previous and previous[0] != split:
                raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'История или кандидат пересекает held-out физический вход/family')
            self.db.execute('INSERT OR IGNORE INTO evidence_partitions VALUES (?,?,?)', (kind, key, split))

    def _index_inputs(self, dataset, maximum):
        count = 0
        for row in iter_records(self.planner, by_role(dataset, 'instances-index')):
            count += 1
            self.stats['instances_read'] += 1
            if self.stats['instances_read'] > maximum:
                raise PlannerError('AGGREGATION_EVIDENCE_BUDGET', 'Фактический индекс входов превышает max_instances')
            saved = read_instance(self.planner, row['reference'])
            identity, family, split = saved['instance_id'], saved['instance_family_id'], saved['split']
            if (row['instance_id'] != identity or row['family_id'] != family or row['split'] != split
                    or dataset.manifest['family_splits'].get(family) != split):
                raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'Index/manifest истории относятся к другому входу')
            sha = row['reference']['sha256']
            if not self.db.execute('INSERT OR IGNORE INTO evidence_members VALUES (?,?)', (dataset.manifest['dataset_id'], sha)).rowcount:
                raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Внутри датасета повторяется вход')
            known = self.db.execute('SELECT physics FROM evidence_inputs WHERE sha=?', (sha,)).fetchone()
            if known is None:
                physics = physical_identity(restore_intent(saved))
                self._partition(physics, family, split)
                self.db.execute('INSERT INTO evidence_inputs VALUES (?,?,?,?,?)', (sha, physics, identity, family, split))
            control_progress(self.planner, stage='active_learning_inputs', completed=self.stats['instances_read'], total=maximum)
        if count != dataset.manifest['instance_count']:
            raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Число входов не соответствует manifest')

    def _identity(self, episode, manifest):
        reference = episode['instance_ref']
        known = self.db.execute('SELECT physics,instance,family,split FROM evidence_inputs WHERE sha=?', (reference['sha256'],)).fetchone()
        if known is None or not self.db.execute('SELECT 1 FROM evidence_members WHERE dataset=? AND sha=?',
                                               (manifest['dataset_id'], reference['sha256'])).fetchone():
            raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Episode не принадлежит instances-index своего датасета')
        physics, identity, family, split = known
        if (episode['instance_id'] != identity or episode['family_id'] != family or split != 'train'
                or manifest['family_splits'].get(family) != 'train'):
            raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'История и физический вход принадлежат разным splits/families')
        return physics

    def _matching_sources(self, episode, heads):
        """Пропуск отсутствующей величины допустим; одинаковое имя другого смысла — нет."""
        for head in heads:
            if head not in episode['metrics']:
                return False
            if episode['label_sources'].get(head) != self.sources[head]:
                raise PlannerError('LABEL_SOURCE_CONFLICT', 'История и модель используют разные величины/fidelity', head=head)
        return True

    def _add(self, row, manifest):
        episode = validate_episode(read_json(self.planner, row['reference']))
        validate_sources(episode, manifest)
        if (episode['episode_id'] != row['episode_id'] or episode['instance_id'] != row['instance_id']
                or episode['split'] != row['split']):
            raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Индекс истории ссылается на другую episode')
        physics = self._identity(episode, manifest)
        reference = json.dumps(row['reference'], sort_keys=True)
        config = self.config.get('pareto_improvement')
        if config and episode['structural_feasible'] and episode['simulation_success'] is True:
            heads = config['objectives']
            if self._matching_sources(episode, heads):
                point = {head: episode['metrics'][head] for head in heads}
                added = self.db.execute('INSERT OR IGNORE INTO evidence_front VALUES (?,?,?)',
                    (physics, json.dumps(point, sort_keys=True), reference)).rowcount
                self.stats['archive_points'] += added
                count = self.db.execute('SELECT COUNT(*) FROM evidence_front WHERE physics=?', (physics,)).fetchone()[0]
                if count > config['max_archive_points']:
                    raise PlannerError('AGGREGATION_EVIDENCE_BUDGET', 'Архив задачи превышает max_archive_points до выделения массива')
        errors = self.config.get('prediction_error')
        if not errors or episode['simulation_success'] is None:
            return
        plan = read_json(self.planner, episode['plan_ref'])
        if (plan.get('plan_id') != episode['episode_id'] or plan.get('instance_ref') != episode['instance_ref']
                or plan.get('actions') != episode['plan']):
            raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Прогноз и измерение истории относятся к разным планам')
        active = plan.get('active_learning', {})
        if not active:
            return
        predictions, models = active.get('ensemble_predictions'), active.get('models')
        if (not isinstance(predictions, list) or not isinstance(models, list) or len(predictions) != len(models)
                or not 1 <= len(models) <= 16
                or any(not isinstance(model, str) or re.fullmatch('[0-9a-f]{64}', model) is None for model in models)
                or len(set(models)) != len(models)):
            raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Нет однозначных моделей сохранённых прогнозов')
        prediction_sources = active.get('prediction_sources', active.get('variance_sources', {}))
        for head, rule in errors['thresholds'].items():
            if not self._matching_sources(episode, [head]):
                continue
            if prediction_sources.get(head) != self.sources[head]:
                raise PlannerError('LABEL_SOURCE_CONFLICT', 'Прошлый прогноз имеет другой паспорт величины', head=head)
            convert = metric_converter(self.sources[head]['unit'], rule['unit'], field=head)
            measured = convert(episode['metrics'][head])
            for prediction, model in zip(predictions, models):
                if prediction is None:
                    continue
                difference = abs(convert(prediction_value(prediction, head)) - measured)
                if not math.isfinite(difference):
                    raise PlannerError('AGGREGATION_EVIDENCE_INVALID', 'Переполнение ошибки прошлого прогноза')
                self.db.execute('INSERT INTO evidence_errors VALUES (?,?,?,?,?,?)',
                                (physics, episode['family_id'], head, difference, reference, model))
                self.stats['comparison_records'] += 1
                self.stats['errors_over_threshold'] += difference > rule['absolute']

    def instance(self, intent, family):
        """Один локальный архив и компактная сводка ошибок; большие таблицы на диске."""
        if not self.config.get('pareto_improvement') and not self.config.get('prediction_error'):
            return None, {'available': False, 'selected': False, 'heads': {}}
        physics = physical_identity(intent)
        self._partition(physics, family, 'train')
        front = None
        config = self.config.get('pareto_improvement')
        if config:
            points = [json.loads(row[0]) for row in self.db.execute(
                'SELECT vector FROM evidence_front WHERE physics=? ORDER BY vector', (physics,))]
            front = HypervolumeImprovement(points, config, self.sources)
        error_report = {'available': False, 'selected': False, 'heads': {}}
        config = self.config.get('prediction_error')
        if config:
            field, key = ('physics', physics) if config['scope'] == 'instance' else ('family', family)
            for head, rule in config['thresholds'].items():
                count, over, maximum = self.db.execute(
                    f'SELECT COUNT(*),SUM(error > ?),MAX(error) FROM evidence_errors WHERE {field}=? AND head=?',
                    (rule['absolute'], key, head)).fetchone()
                evidence = self.db.execute(f'SELECT reference,model FROM evidence_errors WHERE {field}=? AND head=? ORDER BY error DESC,reference,model LIMIT 1', (key, head)).fetchone()
                error_report['heads'][head] = {'available': count > 0, 'comparisons': count,
                    'comparisons_over_threshold': over or 0, 'maximum_absolute_error': maximum,
                    'unit': rule['unit'], 'threshold': rule['absolute'],
                    'example_episode_ref': json.loads(evidence[0]) if evidence else None,
                    'example_model': evidence[1] if evidence else None}
                error_report['available'] |= count > 0
                error_report['selected'] |= bool(over)
            error_report.update(scope=config['scope'], key=key)
        return front, error_report

    def provenance(self):
        """Dataset IDs/manifest hashes входят также в identity новых plan records."""
        return {'datasets': self.snapshots, 'statistics': self.stats, 'identity': digest(self.snapshots)}
