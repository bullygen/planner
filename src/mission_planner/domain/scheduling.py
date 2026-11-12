"""Контракт ответа внешнего планировщика, общий для предметных областей."""
from mission_planner.domain.models import ScheduleCandidate
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError


def checked_schedule_result(result, source, *, operation, revalidate_block_configuration=False):
    """Не принимать чужой тип, недействующую проверку и изменение защищённых действий."""
    if not isinstance(result, ScheduleCandidate):
        raise PlannerError('SCHEDULER_RESULT_INVALID', 'L2 должен вернуть ScheduleCandidate')
    if result.scenario.scenario != source.scenario.scenario:
        raise PlannerError('SCHEDULER_RESULT_MISMATCH', 'Ответ относится к другой предметной задаче')
    if result.status == 'FEASIBLE':
        if result.violations or result.checked_hash != schedule_hash(result):
            raise PlannerError('SCHEDULER_RESULT_INVALID', 'Допустимый ответ должен иметь действующую проверку')
    elif result.checked_hash is not None:
        raise PlannerError('SCHEDULER_RESULT_INVALID', 'Неподтверждённый ответ не должен иметь checked_hash')
    if operation == 'check':
        before, after = source, result
        if revalidate_block_configuration:
            before, after = source.clone(), result.clone()
            for plan in (before, after):
                for placement in plan.blocks:
                    placement.configuration_revalidation = {}
        if schedule_hash(after) != schedule_hash(before):
            raise PlannerError('SCHEDULER_CHECK_CHANGED', 'Проверка не должна перестраивать расписание')
    baseline = source.initial_schedule if operation == 'plan' else source
    if baseline is not None and operation != 'check':
        past = source.scenario.config.get('past_until_s', 0.)
        protected = {action.name: action.to_dict() for action in baseline.actions
                     if action.locked or action.start_s < past}
        actual = {action.name: action.to_dict() for action in result.actions}
        if any(actual.get(name) != value for name, value in protected.items()):
            raise PlannerError('SCHEDULER_PROTECTED_CHANGED', 'L2 изменил прошлое или закреплённое действие')
    from mission_planner.domain.program_origin import record_program_result
    return record_program_result(source, result)
