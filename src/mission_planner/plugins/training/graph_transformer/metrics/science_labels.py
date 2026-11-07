"""Training §20: L4 → неизменяемая сводка, ссылки CAS и источники целей.

Нет списков приборов, видов наблюдений или эвристик по названиям метрик.
Отбор пригодных наблюдений и семантика результата принадлежат L4-плагинам.
"""

import math
from copy import deepcopy

from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import publish_json
from mission_planner.storage.local_project_store import digest
from mission_planner.storage.payloads import externalize

KINDS = ('fast_estimate', 'validated_science_outcome')


def metric_sources(value):
    """Паспорт всех метрик; неизвестный producer/fidelity не угадывается."""
    if not isinstance(value, dict):
        raise PlannerError('LABEL_SOURCE_MISSING', 'L4 не объявил источники научных меток')
    for name, item in value.items():
        if (not isinstance(name, str) or not name or not isinstance(item, dict)
                or set(item) != {'producer', 'quantity', 'unit', 'fidelity', 'label_kind'}
                or any(not isinstance(item[key], str) or not item[key] for key in ('producer', 'quantity', 'fidelity'))
                or item['label_kind'] not in KINDS
                or not (item['unit'] is None or isinstance(item['unit'], str) and item['unit'])):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Неверный источник научной метки', metric=name)
    return deepcopy(value)


def validate_dataset(dataset, schedule):
    """Генератор не может подменить план или конфигурацию научного прибора."""
    if (not isinstance(dataset, SyntheticDataset) or dataset.schedule_hash != schedule_hash(schedule)
            or digest(dataset.scenario.to_dict()) != digest(schedule.scenario.to_dict())):
        raise PlannerError('TRAINING_SCIENCE_INVALID', 'Наблюдения относятся к другому плану или сценарию')


def metadata(science, dataset):
    """Проверить семантику до публикации labels, не выполнять новую науку."""
    if not isinstance(science, ScienceEvaluation) or science.provenance.get('schedule_hash') != dataset.schedule_hash:
        raise PlannerError('TRAINING_SCIENCE_INVALID', 'Научный результат не подтверждает исходное расписание')
    value = science.provenance.get('training_labels')
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'metrics', 'information', 'quality'}
            or value['schema_version'] != 'science-label-sources-1.0'):
        raise PlannerError('LABEL_SOURCE_MISSING', 'L4 требует паспорт training_labels')
    sources = metric_sources(value['metrics'])
    if set(sources) != set(science.metrics) or any(item['unit'] != science.metric_units.get(name) for name, item in sources.items()):
        raise PlannerError('LABEL_SOURCE_INVALID', 'Паспорт L4 не соответствует метрикам или их единицам')
    from mission_planner.physics.units import metric_converter
    checked_units = set()
    for name, item in sources.items():
        number, unit = science.metrics[name], item['unit']
        if type(number) in (int, float) and (not math.isfinite(number) or unit is None):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Научный скаляр требует конечного значения и единицы', metric=name)
        if unit is not None and unit not in checked_units:
            try:
                metric_converter(unit, unit, field=name)
            except PlannerError as error:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Неизвестная единица научной метки', metric=name, unit=unit) from error
            checked_units.add(unit)
    from mission_planner.plugins.twin.label_sources import field_value
    for group in ('information', 'quality'):
        if not isinstance(value[group], dict):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Группа L4 должна быть отображением', group=group)
        for name, item in value[group].items():
            if (not isinstance(name, str) or not name or not isinstance(item, dict)
                    or set(item) != {'path', 'label_kind'} or item['label_kind'] not in KINDS
                    or not isinstance(item['path'], list) or len(item['path']) < 2
                    or item['path'][0] not in ('metrics', 'inference')
                    or any(not (isinstance(key, str) and key or type(key) is int and key >= 0) for key in item['path'])):
                raise PlannerError('LABEL_SOURCE_INVALID', 'Неверная ссылка поля L4', field=name)
            field_value({'inference': science.inference, 'metrics': science.metrics}, item['path'])
    return sources


def summarize(planner, dataset, science, *, dataset_reference=None):
    """Сохранить каждый большой payload один раз; сводка содержит ссылки."""
    sources = metadata(science, dataset)

    def save(role, entity):
        saved = externalize(entity, planner.artifact_store, planner.project.name, threshold_bytes=0)
        return saved, publish_json(planner, role, saved.to_dict()).to_dict()

    data_ref = dataset_reference
    if data_ref is None:
        _, data_ref = save('training-scientific-observations', dataset)
    saved_science, science_ref = save('training-scientific-inference', science)

    def fields(group):
        return {name: {**deepcopy(item), 'reference': science_ref}
                for name, item in science.provenance['training_labels'][group].items()}

    result = {
        'schedule_id': dataset.schedule_hash,
        'science_metrics': {name: value for name, value in science.metrics.items()
                            if sources[name]['label_kind'] == 'validated_science_outcome'},
        'fast_estimate': {name: value for name, value in science.metrics.items()
                          if sources[name]['label_kind'] == 'fast_estimate'},
        'synthetic_observation_summary': {'reference': data_ref, 'record_count': len(dataset.records),
                                           'fidelity': dataset.fidelity},
        'fisher_or_information_metrics': fields('information'),
        'inference_quality': fields('quality'),
        'artifacts': {'synthetic_dataset': data_ref, 'science_evaluation': science_ref},
        'label_sources': sources, 'applicability': list(science.applicability)}
    return saved_science.to_dict(), result
