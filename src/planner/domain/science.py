"""Общая проверка научных данных и результатов без знания прибора или обратной задачи."""
import json
from copy import deepcopy
from numbers import Real

from planner.domain.content import content_identity, digest, json_bytes
from planner.domain.models import ScienceEvaluation, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.physics.units import physical_unit


def science_identity(entity):
    """Каноническое содержание входа; сохраняется в происхождении вызова L4."""
    return digest(content_identity(entity.to_dict()))


def finite_science_payload(entity, *, code='1162_SCIENCE_RESULT_INVALID'):
    """JSON-совместимость и конечные числа; неизвестные значения передаются как None."""
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(entity.to_dict()):
            pass
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError(code, 'Научные данные должны быть конечным JSON; неизвестное — None') from error


def validate_measurement_model(value):
    if (not isinstance(value, dict) or not {'observation', 'parameters'} <= set(value)
            or set(value) - {'observation', 'parameters', 'science', 'science_config'}
            or not isinstance(value['observation'], str) or not value['observation'].strip()
            or not isinstance(value['parameters'], dict)
            or 'science' in value and (not isinstance(value['science'], str) or not value['science'].strip())
            or 'science_config' in value and not isinstance(value['science_config'], dict)):
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Задайте установленный observation и явные параметры модели прибора')
    try:
        json_bytes(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Параметры модели должны быть конечным JSON') from error
    return deepcopy(value)


def checked_instrument_selection(execution, *, engine_id):
    """A declared instrument model receives the selected immutable definition."""
    selection = execution.provenance.get('instrument_selection')
    if (not isinstance(selection, dict) or not isinstance(selection.get('instrument_id'), str)
            or not selection['instrument_id']):
        raise PlannerError('INSTRUMENT_CONTEXT_REQUIRED', 'Модели нужен явно выбранный прибор')
    definitions = execution.schedule.scenario.config.get('system_instruments')
    definition = definitions.get(selection['instrument_id']) if isinstance(definitions, dict) else None
    if (not isinstance(definition, dict) or selection.get('definition_hash') != digest(definition)
            or selection.get('carrier_id') != definition.get('carrier_id')):
        raise PlannerError('INSTRUMENT_CONTEXT_CHANGED', 'Контекст не соответствует закреплённому описанию прибора')
    model = definition.get('measurement_model')
    configured = execution.schedule.scenario.config.get('module_parameters', {})
    if (not isinstance(model, dict) or model.get('observation') != engine_id
            or not isinstance(configured, dict) or digest(configured.get(engine_id)) != digest(model.get('parameters'))
            or 'science_config' in model and digest(execution.schedule.scenario.config.get('science')) != digest(model['science_config'])):
        raise PlannerError('INSTRUMENT_CONTEXT_CHANGED', 'Модель или её параметры отличаются от объявления прибора')
    return selection


def checked_observations(result, execution):
    """Проверить тип ответа и его принадлежность исходному физическому контексту."""
    if not isinstance(result, SyntheticDataset):
        raise PlannerError('OBSERVATION_RESULT_INVALID', 'Генератор должен вернуть SyntheticDataset')
    if (result.schedule_hash != schedule_hash(execution.schedule)
            or science_identity(result.scenario) != science_identity(execution.schedule.scenario)):
        raise PlannerError('OBSERVATION_RESULT_MISMATCH', 'Данные относятся к другому расписанию или физическому контексту')
    finite_science_payload(result)
    return result


def checked_inference(result, dataset):
    """Проверить единицы всех метрик и связь с расписанием, сохранив неизвестные значения."""
    if not isinstance(result, ScienceEvaluation):
        raise PlannerError('SCIENCE_RESULT_INVALID', 'Обработчик должен вернуть ScienceEvaluation')
    finite_science_payload(result)
    if result.provenance.get('schedule_hash', dataset.schedule_hash) != dataset.schedule_hash:
        raise PlannerError('SCIENCE_RESULT_MISMATCH', 'Обработка ссылается на другое расписание')
    def numeric(value):
        if isinstance(value, (list, tuple)):
            return any(numeric(item) for item in value)
        if isinstance(value, dict):
            return any(numeric(item) for item in value.values())
        return isinstance(value, Real) and not isinstance(value, bool)

    for name, value in result.metrics.items():
        if numeric(value) and name not in result.metric_units:
            raise PlannerError('SCIENCE_UNIT_MISSING', 'Для каждой метрики нужна явная единица', metric=name)
        if name in result.metric_units:
            physical_unit(result.metric_units[name])
    result.provenance['schedule_hash'] = dataset.schedule_hash
    return result
