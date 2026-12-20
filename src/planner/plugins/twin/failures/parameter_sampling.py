"""Общий L3: полные условные распределения входов выбранного twin.

Именованные модели могут заменить общее распределение одной страты через
sampling_override. Независимость наборов не предполагается: их ковариации
не склеиваются и не дополняются нулями. Физические пути объявляет плагин.
"""

from planner.domain.data.parameter_units import prepare_parameters
from planner.errors import PlannerError
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.units import physical_unit
from planner.plugins.twin.failures.dispatch import selected_model, validate_faults
from planner.ports.schema import finite_number


def validate_distribution(configuration):
    """Форма распределения проверяется до любых L2/L3 запусков."""
    parameters = configuration.get('parameters', [])
    if not isinstance(parameters, list) or any(not isinstance(p, dict) for p in parameters):
        raise PlannerError('PARAMETER_INVALID', 'parameters должен быть списком деклараций')
    if not parameters:
        if 'parameter_covariance' in configuration:
            raise PlannerError('COVARIANCE_INVALID', 'Ковариация задана без случайных параметров')
        return
    covariance_matrix(configuration.get('parameter_covariance'), size=len(parameters))
    for parameter in parameters:
        physical_unit(parameter.get('unit'))
        if (set(parameter) != {'path', 'mean', 'unit'} or not parameter['path']
                or not finite_number(parameter['mean'])):
            raise PlannerError('PARAMETER_INVALID', 'Случайный параметр требует ровно path, конечный mean и unit')


def prepare_sampling(configuration, snapshot, registry, *, schedule=None):
    """Вернуть общий fallback и полный вход каждой страты, без выборки случайных чисел.

Один и тот же preflight используется до F0/F1 и в MC. Одинаковый fallback
разделяется между стратами; матрица не размножается для каждой реализации.
"""
    validate_distribution(configuration)
    validate_faults(snapshot, registry, configuration, schedule=schedule)
    base = prepare_parameters(configuration, snapshot, registry)
    strata = configuration.get('fault_strata', [{'name': 'nominal', 'probability': 1., 'changes': []}])
    plans = []
    for stratum in strata:
        failures = stratum.get('failures', [])
        provider = getattr(selected_model(snapshot, registry), 'sampling_override', None) if failures else None
        override = provider(snapshot, stratum) if callable(provider) else None
        if override is None:
            prepared = base
        else:
            if (not isinstance(override, dict) or set(override) != {'distribution', 'failures'}
                    or not isinstance(override['distribution'], dict)
                    or set(override['distribution']) != {'parameters', 'parameter_covariance'}
                    or not override['distribution']['parameters']
                    or not isinstance(override['failures'], list)):
                raise PlannerError('FAULT_MODEL_CONTRACT_INVALID', 'sampling_override возвращает полное distribution и оставшиеся failures')
            validate_distribution(override['distribution'])
            prepared = prepare_parameters(override['distribution'], snapshot, registry)
            failures = override['failures']
        plans.append({'prepared': prepared, 'failures': failures, 'conditional': override is not None})
    return base, plans
