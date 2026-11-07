"""Training: подключаемый учитель, его действительные параметры и идентичность.

Общий pipeline не создаёт solver и не редактирует его предметные настройки.
Адаптер выбирает доверенный установленный движок и объявляет область проверки.
"""

import json
from dataclasses import dataclass

from mission_planner.domain import EngineSpec, ExperimentIntent, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain

GENERATORS = {'GDS', 'GDS_RANDOM_RESTART', 'GDS_PERTURBED', 'RANDOMIZED_GREEDY', 'BEAM_SEARCH',
              'NEURAL_POLICY', 'NEURAL_POLICY_GDS_REPAIR', 'MANUAL_PLAN', 'REFERENCE_SOLVER'}


@dataclass(frozen=True)
class PreparedTeacher:
    """Один подготовленный вызов; параметры входят в provenance и ключ кэша."""

    intent: ExperimentIntent
    engine: object
    generator_id: str
    parameters: dict
    label_scope: str


def prepare_teacher(planner, intent, *, seed, restart=0, physical_checks=False):
    """Выбрать teacher плагином, сохранив исходный intent и его физическую задачу."""
    from mission_planner.app.registry import implementation_manifest
    from mission_planner.plugins.training.graph_transformer.data.production import physical_identity
    if type(seed) is not int or type(restart) is not int or restart < 0 or type(physical_checks) is not bool:
        raise PlannerError('TEACHER_CONFIG_INVALID', 'Нужны целые seed/restart и явный boolean physical_checks')
    adapter = training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins())
    candidate = intent.clone()
    candidate.seed = seed
    prepared = adapter.teacher(planner, candidate, restart=restart, physical_checks=physical_checks)
    if (not isinstance(prepared, PreparedTeacher) or not isinstance(prepared.intent, ExperimentIntent)
            or not isinstance(prepared.generator_id, str) or prepared.generator_id not in GENERATORS or not isinstance(prepared.parameters, dict)
            or prepared.label_scope != ('physical' if physical_checks else 'structural_only')
            or type(prepared.intent.seed) is not int or prepared.intent.seed != seed
            or physical_identity(prepared.intent) != physical_identity(intent)
            or not callable(getattr(prepared.engine, 'plan', None))):
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Учитель нарушает seed, физический вход или область проверки')
    spec = getattr(prepared.engine, 'spec', None)
    if (not isinstance(spec, EngineSpec) or spec.kind != 'scheduler' or spec.contract_version != '1.0'
            or intent.scenario.scenario not in spec.scenarios):
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Учитель не поддерживает scheduler/scenario контракт')
    metadata = {'generator_id': prepared.generator_id, 'engine': spec.to_dict(), 'parameters': prepared.parameters,
                'label_scope': prepared.label_scope, 'seed': seed, 'restart': restart,
                'adapter': {'version': adapter.VERSION, 'implementation': implementation_manifest(type(adapter)),
                            'inputs': adapter.provenance_inputs() if hasattr(adapter, 'provenance_inputs') else {}},
                'engine_inputs': prepared.engine.provenance_inputs() if hasattr(prepared.engine, 'provenance_inputs') else {}}
    try:
        # Отделить паспорт от изменяемого состояния движка до plan().
        metadata = json.loads(json.dumps(metadata, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Паспорт учителя должен быть конечным JSON') from error
    return prepared, metadata


def run_teacher(prepared):
    """Вызвать подготовленный solver и проверить тип/прибор до записи результата."""
    scenario = prepared.intent.scenario.scenario
    result = prepared.engine.plan(prepared.intent)
    if not isinstance(result, ScheduleCandidate) or result.scenario.scenario != scenario:
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Учитель должен вернуть ScheduleCandidate того же прибора')
    return result


def check_plan(planner, schedule):
    """Структурную проверку после чтения/изменения выполняет адаптер прибора."""
    scenario = schedule.scenario.scenario
    adapter = training_domain(scenario, plugins=planner.registry.application_plugins())
    result = adapter.check_plan(planner, schedule)
    if not isinstance(result, ScheduleCandidate) or result.scenario.scenario != scenario:
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Checker должен вернуть ScheduleCandidate того же прибора')
    return result


def perturbation_generator(planner, scenario):
    """Не называть результат неизвестного solver возмущением GDS."""
    adapter = training_domain(scenario.scenario, plugins=planner.registry.application_plugins())
    value = adapter.perturbation_generator_id
    if value not in GENERATORS:
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Неизвестный класс источника локального возмущения')
    return value
