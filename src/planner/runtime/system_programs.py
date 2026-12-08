"""Подготовка программы общего состава без второго механизма исполнения."""
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime

from planner.runtime.functional_modules import _function_identity
from planner.runtime.system_inputs import selected_adapter
from planner.domain import ExperimentIntent
from planner.errors import PlannerError
from planner.plugins.experiment.system_bindings import read_bound_system, restore_bound_input
from planner.storage.local_project_store import digest


@dataclass(frozen=True)
class SystemProgramContext:
    """Изолированные входы компилятора и помощь в оформлении обычного Intent."""

    system: dict
    assignments: list
    input_ref: str
    source: object
    input_objects: dict = field(default_factory=dict)

    def endpoint(self, component_id, role):
        """Разрешить физический конец связи по закреплённому описанию другого входа."""
        rows = [row for row in self.assignments if row['component_id'] == component_id
                and role in row['provided_roles']]
        if len(rows) != 1:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Нужен единственный исполнитель роли',
                               component_id=component_id, role=role)
        assignment = rows[0]
        described = self.input_objects.get(assignment['input_ref'], {}).get(assignment['object_id'])
        if described is None:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Нет закреплённого описания конца связи')
        return {**deepcopy(assignment), 'identity': deepcopy(described['identity'])}

    def object_id(self, component_id):
        """Вернуть единственное явное соответствие объекта внутри выбранного входа."""
        rows = [row for row in self.assignments if row['component_id'] == component_id
                and row['input_ref'] == self.input_ref]
        if len(rows) != 1:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED',
                'Нужно явное соответствие объекта в этом входе модели', component_id=component_id, input_ref=self.input_ref)
        return rows[0]['object_id']

    def result(self, intent, *, observation_goals=None, transfer_goals=None, support_goals=()):
        """Оформить связь общих запросов с целями результата без расчёта физики."""
        return {'intent': intent,
            'observation_goals': ({row['id']: [row['id']] for row in self.system['observations']}
                                  if observation_goals is None else observation_goals),
            'transfer_goals': ({row['id']: [row['id']] for row in self.system['transfers']}
                               if transfer_goals is None else transfer_goals),
            'support_goals': list(support_goals)}


def _coverage(result, system):
    """Ни один общий запрос и ни одна добавленная цель не должны исчезнуть молча."""
    if not isinstance(result, dict) or set(result) != {'intent', 'observation_goals', 'transfer_goals', 'support_goals'}:
        raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Нужны программа и соответствия всех её целей')
    intent = result['intent']
    if not isinstance(intent, ExperimentIntent):
        raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Компилятор должен вернуть ExperimentIntent')
    names = {goal.name for goal in intent.goals.get_items()}
    mapped = []
    for key, section in (('observation_goals','observations'), ('transfer_goals','transfers')):
        mapping = result[key]
        if not isinstance(mapping, dict) or set(mapping) != {row['id'] for row in system[section]}:
            raise PlannerError('SYSTEM_PROGRAM_COVERAGE', 'Не все запросы общего состава отражены в программе', section=section)
        for goals in mapping.values():
            if (not isinstance(goals, list) or not goals or
                    any(not isinstance(name, str) or name not in names for name in goals)):
                raise PlannerError('SYSTEM_PROGRAM_COVERAGE', 'Соответствие указывает на отсутствующие цели')
            mapped.extend(goals)
    support = result['support_goals']
    if not isinstance(support, list) or any(not isinstance(name,str) or name not in names for name in support):
        raise PlannerError('SYSTEM_PROGRAM_COVERAGE', 'Нужен список объявленных служебных целей')
    mapped.extend(support)
    if len(mapped) != len(set(mapped)) or set(mapped) != names:
        raise PlannerError('SYSTEM_PROGRAM_COVERAGE', 'Нативные цели должны быть перечислены ровно один раз')
    return intent


def compile_system_program(planner, product):
    """Создать программу исполнителя или общий план для нескольких моделей.

    Здесь выполняется только подготовка. Несколько моделей получают одно
    расписание через координатор; отдельные локальные L2 не запускаются.
    """
    materialized = planner.materialize(product)
    bound = read_bound_system(materialized, require_complete=True)
    system = bound['system']
    if not system['observations'] and not system['transfers']:
        raise PlannerError('SYSTEM_PROGRAM_EMPTY', 'Задайте наблюдения или передачи общего эксперимента')
    if not bound['stateful_inputs']:
        raise PlannerError('SYSTEM_PROGRAM_COORDINATION_REQUIRED', 'Нет входа модели для исполнения программы')
    if 'joint_science' in system and len(bound['stateful_inputs']) < 2:
        raise PlannerError('SYSTEM_JOINT_SCIENCE_REQUIRED', 'Совместный профиль требует исполнения нескольких физических входов')
    from planner.runtime.system_workflow import read_workflow, validate_workflow
    workflow = read_workflow(planner, bound)
    if len(bound['stateful_inputs']) > 1:
        from planner.runtime.system_composition import compile_composed_system
        program = compile_composed_system(planner, materialized, bound)
        if workflow is not None:
            validate_workflow(planner, workflow, scenario=program.scenario)
        return program
    program = prepare_model_program(planner, materialized, bound, bound['stateful_inputs'][0], system)
    if system.get('planning'):
        raise PlannerError('SYSTEM_SEARCH_SETTINGS',
            'Настройки общего поиска предназначены нескольким моделям; для одной задайте параметры её планировщика во входе')
    if system.get('objectives'):
        from planner.domain.objectives import objective_units
        program.scenario.config['objectives'] = deepcopy(system['objectives'])
        objective_units(program.scenario)
    if 'seed' in system:
        program.seed = program.scenario.seed = system['seed']
    if workflow is not None:
        validate_workflow(planner, workflow, scenario=program.scenario)
    return program


def prepare_model_program(planner, materialized, bound, input_ref, system):
    """Подготовить локальную часть общей программы, сохраняя контракт входа."""
    source = restore_bound_input(planner, materialized, input_ref)
    adapter = selected_adapter(planner.registry.application_plugins(), source,
                               bound['inputs'][input_ref]['description']['adapter'])
    if adapter.prepare is None:
        raise PlannerError('SYSTEM_PROGRAM_UNAVAILABLE', 'Описатель входа не предоставляет подготовку общей программы')
    before = digest(source.to_dict())
    input_objects = {name: {row['id']: deepcopy(row) for row in record['description']['objects']}
                     for name, record in bound['inputs'].items()}
    context = SystemProgramContext(deepcopy(system), deepcopy(bound['assignments']), input_ref, source, input_objects)
    context_identity = digest({'system': context.system, 'assignments': context.assignments,
                               'input_ref': context.input_ref, 'input_objects': context.input_objects})
    result = adapter.prepare(source, context)
    if digest(source.to_dict()) != before or digest({'system': context.system, 'assignments': context.assignments,
                                                    'input_ref': context.input_ref, 'input_objects': context.input_objects}) != context_identity:
        raise PlannerError('SYSTEM_PROGRAM_INPUT_CHANGED', 'Компилятор изменил переданные входы')
    intent = _coverage(result, system)
    if intent.initial_schedule is not None or intent.blocks:
        raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Новая программа требует собственной проверки расписания')
    if isinstance(source, ExperimentIntent) and intent.scenario.to_dict() != source.scenario.to_dict():
        raise PlannerError('SYSTEM_PROGRAM_PHYSICS_CHANGED', 'Подготовка программы не должна менять физические входы или профиль')
    if (datetime.fromisoformat(intent.scenario.epoch_utc), intent.scenario.horizon_s) != (
            datetime.fromisoformat(system['epoch_utc']), system['horizon_s']):
        raise PlannerError('SYSTEM_PROGRAM_CLOCK_MISMATCH', 'Программа должна использовать общую эпоху и горизонт')
    stamp = {'system_name': bound['system_name'], 'system_hash': bound['system_hash'],
             'binding_hash': materialized.provenance['binding_hash'], 'input_ref': input_ref,
             'compiler': adapter.name, 'implementation': _function_identity(adapter.prepare),
             'observation_goals': deepcopy(result['observation_goals']),
             'transfer_goals': deepcopy(result['transfer_goals']), 'support_goals': list(result['support_goals'])}
    intent = intent.clone()
    intent.name = system['system_id'] + '-program'
    from planner.runtime.system_timing import apply_program_timing
    apply_program_timing(intent, system, {**result['observation_goals'], **result['transfer_goals']})
    from planner.runtime.system_requirements import apply_requirements
    apply_requirements(intent, system, {**result['observation_goals'], **result['transfer_goals']})
    from planner.runtime.system_state import bind_state_conditions
    bind_state_conditions(planner, intent, context, {**result['observation_goals'], **result['transfer_goals']})
    state_conditions = [deepcopy(item) for goal in intent.goals.get_items()
                        for item in goal.provenance.get('system_state_conditions', [])]
    if state_conditions:
        stamp['state_conditions'] = state_conditions
    from planner.domain.program_origin import constraint_identities, goal_identities
    stamp['goal_identities'] = goal_identities(intent.goals)
    # Object keys can be sorted when a prepared program is saved. The list preserves its declaration.
    stamp['goal_declaration_order'] = list(stamp['goal_identities'])
    stamp['constraint_identities'] = constraint_identities(intent.scenario)
    intent.provenance['system_program'] = deepcopy(stamp)
    intent.provenance.pop('system_generated_goals', None)
    intent.provenance.pop('system_generated_constraints', None)
    if intent.provenance.get('input_form') == source.provenance.get('input_form'):
        intent.provenance.pop('input_form', None)
    intent.scenario.provenance['system_program'] = deepcopy(stamp)
    return intent
