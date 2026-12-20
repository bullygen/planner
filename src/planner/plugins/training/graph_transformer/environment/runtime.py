"""Training §10: выбор baseline и учёт native вызовов установленным адаптером.

Здесь нет имён приборов, импорта решателя или класса физического симулятора.
Общий learned поиск вызывает этот контракт, а структурные перезапуски — teacher.
"""

from planner.domain import EngineSpec
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.environment.registry import training_domain


# Оба движка объявляют зависимости относительно plugins/<уровень>/optimization.
LEARNED_FILES = {
    'schema_validation': '../../../ports/schema.py',
    'runtime': '../../training/graph_transformer/environment/runtime.py',
    'teachers': '../../training/graph_transformer/environment/teachers.py',
    'inference': '../../training/graph_transformer/inference/engine.py',
    'request_contract': '../../training/graph_transformer/inference/request_contract.py',
    'graph_size_ood': '../../training/graph_transformer/inference/graph_size_ood.py',
    'model_contract': '../../training/graph_transformer/model/contracts.py',
    'model_contract_schema': '../../training/graph_transformer/model/schemas/model-contract-1.0.json',
}


def supported_scenarios(planner):
    """Learned engine обслуживает только явно установленные учебные адаптеры."""
    names = sorted({name for plugin in planner.registry.application_plugins() for name in plugin.training_domains})
    if not names:
        raise PlannerError('TRAINING_DOMAIN_UNSUPPORTED', 'Нет установленных учебных адаптеров')
    return names


def runtime_scheduler(planner, scenario, *, twin=None):
    """Адаптер выбирает классический plan/check/repair без рекурсии learned engine."""
    adapter = training_domain(scenario.scenario, plugins=planner.registry.application_plugins())
    factory = getattr(adapter, 'runtime_scheduler', None)
    if not callable(factory):
        raise PlannerError('TRAINING_RUNTIME_UNSUPPORTED', 'Адаптер не объявил runtime_scheduler', scenario=scenario.scenario)
    engine = factory(planner, scenario, twin=twin)
    spec = getattr(engine, 'spec', None)
    if (not isinstance(spec, EngineSpec) or spec.kind != 'scheduler' or spec.contract_version != '1.0'
            or scenario.scenario not in spec.scenarios
            or any(not callable(getattr(engine, method, None)) for method in ('plan', 'check', 'repair'))):
        raise PlannerError('TRAINING_RUNTIME_INVALID', 'Baseline должен поддерживать plan/check/repair и выбранный прибор')
    # A wrapper can forward the same learned engine under a different Python class.
    if spec.plugin_id == 'learned' and spec.capabilities.get('baseline_fallback') is True:
        raise PlannerError('TRAINING_RUNTIME_INVALID', 'Learned engine не может быть собственным baseline')
    return engine


def native_calls(planner, scenario, counted_twin):
    """Смысл native счётчика задаёт адаптер; отсутствие метода не означает ноль."""
    adapter = training_domain(scenario.scenario, plugins=planner.registry.application_plugins())
    measure = getattr(adapter, 'native_calls', None)
    if not callable(measure):
        raise PlannerError('TRAINING_RUNTIME_UNSUPPORTED', 'Адаптер не объявил native_calls', scenario=scenario.scenario)
    value = measure(counted_twin)
    if type(value) is not int or value < 0:
        raise PlannerError('TRAINING_RUNTIME_INVALID', 'Native счётчик должен быть неотрицательным integer')
    return value
