"""Training §44: паспорт вызванного экземпляра L3/L4, без знания прибора.

Установленный plugin объявляет внешние входы через provenance_inputs и файлы
реализации через IMPLEMENTATION_FILES. ID задачи не заменяет hash её содержимого.
"""

import json

from planner.runtime.engines.implementation import implementation_manifest
from planner.errors import PlannerError

PROVENANCE_ERRORS = frozenset({'0953_PROVENANCE_INPUT_CHANGED', '0373_ENGINE_PROVENANCE_INVALID',
    '1067_ROLLOUT_CONTRACT_INVALID', '0084_ARTIFACT_CHANGED', '0085_ARTIFACT_CORRUPTED'})


def passport(component, scenario=None):
    """Неизменяемый конечный JSON: класс, код, spec/version и внешние входы."""
    cls = type(component)
    value = {'class': cls.__module__ + '.' + cls.__qualname__,
             'implementation': implementation_manifest(cls)}
    if hasattr(component, 'spec'):
        value['spec'] = component.spec.to_dict()
    else:
        value['version'] = component.VERSION
    if hasattr(component, 'provenance_inputs'):
        value['inputs'] = component.provenance_inputs()
    if scenario is not None and hasattr(component, 'scenario_provenance_inputs'):
        value['scenario_inputs'] = component.scenario_provenance_inputs(scenario)
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Паспорт исполнителя должен быть конечным JSON') from error


def prepared(component, scenario=None):
    """Наличие экземпляра ещё не означает вызов его физической/научной модели."""
    return {'passport': passport(component, scenario), 'call_status': 'not_called'}


def unchanged(component, expected, scenario=None):
    """Изменённые во время вычисления входы не могут дать воспроизводимый label."""
    if passport(component, scenario) != expected:
        raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Код или внешние входы исполнителя изменились во время расчёта')


def invoke(component, record, method, *args, scenario=None, **kwargs):
    """Научные вызовы проходят общий контракт; статус описывает сам вызов библиотеки."""
    kind = getattr(getattr(component, 'spec', None), 'kind', None)
    if (kind, method) in {('observation', 'generate'), ('science', 'infer')}:
        from planner.runtime.engines.science import run_science
        return run_science(component, method, *args, caller=lambda *a, **kw:
            _invoke(component, record, method, *a, scenario=scenario, **kw), **kwargs)
    return _invoke(component, record, method, *args, scenario=scenario, **kwargs)


def _invoke(component, record, method, *args, scenario=None, **kwargs):
    """Различить отсутствие вызова, исключение и возвращённый результат модели."""
    unchanged(component, record['passport'], scenario)
    record['call_status'] = 'running'
    try:
        value = getattr(component, method)(*args, **kwargs)
    except BaseException:
        record['call_status'] = 'raised'
        raise
    else:
        record['call_status'] = 'returned'
        return value
    finally:
        unchanged(component, record['passport'], scenario)
