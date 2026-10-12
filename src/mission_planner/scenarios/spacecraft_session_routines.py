"""Spacecraft/SVLBI: процедуры дочерних научных программ в общем SOAP twin.

Общий реестр повторно компилирует контракт. Этот сценарий отвечает только
за выбор фактического дочернего L4 и преобразование временной оси сеанса.
"""

from mission_planner.domain import RoutineDefinition
from mission_planner.domain.hierarchy import node_hash
from mission_planner.domain.routines import validate_routine_bindings


def transfer_routines(mission, result, source, *, engines=None, routines=None):
    """Подготовить перенос и вернуть функцию для целей импортируемого сеанса."""
    validate_routine_bindings(mission)
    validate_routine_bindings(source)
    bound = any(g.provenance.get('routine') for obj in (mission, source) for g in obj.goals.get_items())
    if not bound:
        return lambda goal, offset: goal
    if engines is None:
        from mission_planner.app.registry import default_registry
        engines = default_registry()
    if routines is None:
        from mission_planner.app.routines import default_routine_registry
        routines = default_routine_registry(engines.application_plugins())

    effective_contexts = {}  # Не копировать весь миссионный каталог для каждой процедуры.

    def transfer(goal, context, offset):
        if not goal.provenance.get('routine'):
            return goal
        raw = context.config['routine_definitions'][goal.provenance['routine']['definition']]
        definition = raw if isinstance(raw, RoutineDefinition) else RoutineDefinition.from_dict(raw)
        # L3 исполняет миссионный аппарат; L4 использует сохранённый профиль
        # соответствующей программы. Тот же выбор делает MissionObservationEngine.
        if id(context) not in effective_contexts:
            effective = result.scenario.clone()
            effective.scenario = context.scenario
            effective.profile = context.profile.clone()
            effective.profile.twin = result.scenario.profile.twin
            effective_contexts[id(context)] = effective
        effective = effective_contexts[id(context)]
        return routines.rebind(goal, definition, source_scenario=context, target_scenario=result.scenario,
                               execution_scenario=effective, engines=engines, clock_offset_s=offset)

    if mission.scenario.profile.to_dict() != result.scenario.profile.to_dict():
        # Первый импорт переводит и ранее созданные SD процедуры на диспетчер
        # миссионной науки. Команды неизменны, прежняя проверка новой версии не принадлежит.
        for goal in result.goals.get_items():
            goal.provenance = transfer(goal, mission.scenario, 0.).provenance

        def update_node(node):
            for child in node.children:
                update_node(child)
            for goal in node.goals.get_items() if node.goals is not None else []:
                goal.provenance = transfer(goal, mission.scenario, 0.).provenance
            if node.contract is not None:
                node.contract.validated_config_hashes = []
            if node.mode == 'FROZEN':
                node.provenance['content_hash'] = node_hash(node)

        for placement in result.blocks:
            update_node(placement.node)
            placement.configuration_revalidation = {}
    return lambda goal, offset: transfer(goal, source.scenario, offset)
