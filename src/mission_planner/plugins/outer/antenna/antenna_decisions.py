"""L1 antennaarray: дискретный выбор источника и состава сети."""

from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.antenna.antenna_candidates import apply_candidate_choice


class AntennaChoice:
    """Обработчик переменной для общего DecisionCodec; физику проверяют L2/L3."""

    IMPLEMENTATION_FILES = {'candidates': '../../scheduler/antenna/antenna_candidates.py'}

    def apply(self, intent, spec, value):
        """Изменить отдельную копию задачи."""
        apply_candidate_choice(intent, spec, value)

    def repaired(self, spec, evaluation, requested):
        """Номер фактически исполненного варианта; omitted сохраняет запрос."""
        action = next((a for a in evaluation.schedule.actions if a.goal_id == spec['goal_id']), None)
        if action is None:
            return requested
        actual = action.target_id if spec['kind'] == 'source_choice' else action.resources
        try:
            return spec['choices'].index(actual)
        except ValueError as error:
            raise PlannerError('REPAIRED_DECISION_OUTSIDE_BOUNDS', 'Антенный L2 выбрал вариант вне choices L1') from error
