"""Training §18: проверить источники L3 до формирования targets/tensors.

Общий код не знает приборов и не угадывает producer по имени величины.
Пути выбирает twin. Необъявленные числовые diagnostics не становятся heads.
"""

import math
from copy import deepcopy

from planner.errors import PlannerError
from planner.physics.units import metric_converter
from planner.plugins.twin.label_sources import empty_sources, field_value, origin


def validate_sources(value, state):
    """Проверить descriptor, единицы, пути и значения без изменения исходника."""
    if value is None:
        if state:
            raise PlannerError('LABEL_SOURCE_MISSING', 'L3 должен явно объявить физические учебные величины; источник по сценарию не угадывается')
        return empty_sources()
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'state', 'execution', 'telemetry'}
            or value['schema_version'] != 'physical-label-sources-1.0'):
        raise PlannerError('LABEL_SOURCE_INVALID', 'Неверный контракт физических источников L3')
    checked_units = set()
    for group in ('state', 'execution', 'telemetry'):
        if not isinstance(value[group], dict):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Нужно отображение имён физических меток')
        for name, descriptor in value[group].items():
            required = {'producer', 'quantity', 'unit', 'fidelity'} | ({'path'} if group == 'state' else set())
            if (not isinstance(name, str) or not name or not isinstance(descriptor, dict) or set(descriptor) != required
                    or any(not isinstance(descriptor[key], str) or not descriptor[key] for key in required - {'path'})):
                raise PlannerError('LABEL_SOURCE_INVALID', 'Нужны явные producer/quantity/unit/fidelity', field=name)
            try:
                if descriptor['unit'] not in checked_units:
                    metric_converter(descriptor['unit'], descriptor['unit'], field=name)
                    checked_units.add(descriptor['unit'])
            except PlannerError as error:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Неизвестная единица физической метки', field=name) from error
            if group == 'state':
                path = descriptor['path']
                if (not isinstance(path, list) or not path or any(
                        not (isinstance(key, str) and key or type(key) is int and key >= 0) for key in path)):
                    raise PlannerError('LABEL_SOURCE_INVALID', 'Нужен непустой JSON путь поля', field=name)
                actual = field_value(state, path)
                if not isinstance(actual, (int, float)) or isinstance(actual, bool) or not math.isfinite(actual):
                    raise PlannerError('LABEL_SOURCE_INVALID', 'Объявленная метка должна быть конечным числом', field=name)
    return deepcopy(value)


def capture(execution):
    """Сохранённый паспорт принадлежит этому L3; общие счётчики отделены от физики."""
    result = validate_sources(execution.provenance.get('label_sources'), execution.final_state)
    for name, unit in (('completed_exposure_s', 's'), ('completed_actions', '1')):
        result['execution'][name] = origin('L3.executed_actions', name, unit, 'confirmed_action_accounting')
    # Единицы descriptor должны совпадать с единицами фактического producer.
    for group, declared in (('execution', execution.metric_units), ('telemetry', execution.telemetry_units)):
        for name, unit in declared.items():
            descriptor = result[group].get(name)
            if descriptor is not None and descriptor['unit'] != unit:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Паспорт и единицы результата расходятся', field=name)
    return result


def retain_execution(planner, adapter, execution, label, split, diagnostic_every):
    """Единая политика сохранения данных L3 для штатных и возмущённых запусков."""
    label['provenance']['execution'] = execution.to_dict()['provenance']
    retain = getattr(adapter, 'retain_rollout_outputs', None)
    if retain is not None:
        raw = split in ('test', 'ood_test') or not execution.success or (
            diagnostic_every > 0 and label['provenance']['seed'] % diagnostic_every == 0)
        retain(planner, execution, label, retain_raw=raw)


def selected_values(labels):
    """Только явные state fields; не обходить всю историю FIFO или другие diagnostics."""
    sources = validate_sources(labels.get('physical_label_sources'), labels.get('physical_outcome'))
    for name, descriptor in sources['state'].items():
        yield name, float(field_value(labels['physical_outcome'], descriptor['path']))
