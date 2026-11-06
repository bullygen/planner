"""Отдельный L2: scipy.optimize.linear_sum_assignment и независимый антенный L3.

Учебный алгоритм назначает обязательные сканы в непересекающиеся интервалы.
Он не вызывает GDS, не интегрирует движение и не генерирует научные измерения.
"""
import math
from copy import copy, deepcopy
from itertools import pairwise

import numpy as np
from scipy.optimize import linear_sum_assignment

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate, ScenarioWorkflow
from mission_planner.app.registry import engine_spec
from mission_planner.domain import Action, ExperimentIntent, ScheduleCandidate, TimeWindow, Violation
from mission_planner.domain.plans import intent_from_schedule
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.ports.runtime_budget import check_budget

WORKFLOW = 'example-scipy-assignment'


def _seconds(value):
    """Принять конечное неотрицательное время в SI-секундах."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise PlannerError('ASSIGNMENT_INPUT', 'Нужно конечное неотрицательное время в секундах')
    return float(value)


class ScipySlotScheduler:
    """Минимальное смещение от предпочтительного времени на конечном наборе интервалов."""
    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_PACKAGES = ('scipy', 'asc-mission-planner')

    def __init__(self):
        self.twin = None
        self.control = None
        self.spec = engine_spec(type(self), 'scheduler', WORKFLOW, physical_checks=True,
            repair=True, local_window=False, local_quantum=False,
            block_configuration_revalidation=False)

    def with_twin(self, twin):
        """Связать отдельный экземпляр с L3; реестр остаётся неизменным."""
        result = copy(self)
        result.twin = twin
        return result

    def bind_run_control(self, control):
        """Общая остановка проверяется до и после короткого вызова SciPy."""
        self.control = control

    def _check_control(self):
        if self.control is not None:
            self.control.check()
        else:
            check_budget()

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Проверять заданные действия, не перестраивая их алгоритмом назначения."""
        if revalidate_block_configuration or schedule.blocks:
            raise PlannerError('ASSIGNMENT_UNSUPPORTED', 'Этот пример не поддерживает иерархические блоки')
        if dynamics and twin is None:
            raise PlannerError('TWIN_REQUIRED', 'Нужен выбранный цифровой двойник')
        self._check_control()
        return check_schedule(schedule, dynamics=dynamics, twin=twin)

    def plan(self, intent):
        """Решить задачу назначения до 32 целей/интервалов и проверить всю последовательность.

        config.external_assignment содержит slots_s, slot_duration_s и
        preferred_start_s. Сетка, окна, прошлое и закрепления ограничивают
        матрицу; ограничения движения проверяются затем выбранным L3.
        """
        self._check_control()
        goals = list(intent.goals.get_items())
        config = intent.scenario.config
        options = config.get('external_assignment', {})
        if (not isinstance(options, dict) or set(options) - {'slots_s', 'slot_duration_s', 'preferred_start_s'}
                or intent.blocks or intent.decisions or any(goal.optional for goal in goals)):
            raise PlannerError('ASSIGNMENT_UNSUPPORTED', 'Нужны обязательные цели без блоков и решений L1')
        slots = options.get('slots_s')
        if not isinstance(slots, list) or not 1 <= len(slots) <= 32 or not 1 <= len(goals) <= 32:
            raise PlannerError('ASSIGNMENT_INPUT', 'Нужны 1..32 цели и 1..32 интервала')
        slots = [_seconds(value) for value in slots]
        duration = _seconds(options.get('slot_duration_s'))
        quantum = intent.scenario.time_quantum_s
        if (duration <= 0 or any(b < a + duration for a, b in pairwise(slots))
                or any(abs(value / quantum - round(value / quantum)) > 1e-6 for value in slots)
                or slots[-1] + duration > intent.scenario.horizon_s
                or any(goal.duration_s > duration for goal in goals)):
            raise PlannerError('ASSIGNMENT_INPUT', 'Интервалы должны помещаться в горизонт и не пересекаться')
        preferred = options.get('preferred_start_s', {})
        if not isinstance(preferred, dict) or set(preferred) - {goal.name for goal in goals}:
            raise PlannerError('ASSIGNMENT_INPUT', 'Неизвестная цель в preferred_start_s')
        preferred = {name: _seconds(value) for name, value in preferred.items()}
        past = _seconds(config.get('past_until_s', 0.))
        baseline = intent.initial_schedule
        old = {action.goal_id: action for action in baseline.actions} if baseline is not None else {}
        if baseline is not None and (baseline.blocks or len(old) != len(baseline.actions)):
            raise PlannerError('ASSIGNMENT_UNSUPPORTED', 'Нужно не более одного простого действия на цель')
        fixed = {action.goal_id: action for action in old.values() if action.locked or action.start_s < past}
        for saved in config.get('locked_actions', []):
            action = Action.from_dict(saved)
            previous = fixed.get(action.goal_id)
            if previous is not None and previous.to_dict() != action.to_dict():
                raise PlannerError('ASSIGNMENT_INPUT', 'Противоречащие закрепления')
            fixed[action.goal_id] = action
        if set(fixed) - {goal.name for goal in goals}:
            raise PlannerError('ASSIGNMENT_INPUT', 'Защищённое действие ссылается на неизвестную цель')
        scene = intent.scenario.clone()
        # Checker получает точные записи прошлого и закреплений, а L3 — исходную эпоху.
        scene.config['locked_actions'] = [action.to_dict() for action in fixed.values()]
        candidate = ScheduleCandidate(name='assignment-plan', scenario=scene, goals=intent.goals.clone())
        matrix = np.full((len(goals), len(slots)), np.inf)
        for row, goal in enumerate(goals):
            anchor = fixed.get(goal.name)
            if anchor is not None and (anchor.duration_s > duration or anchor.target_id != goal.target_id
                    or anchor.kind != goal.kind or anchor.resources != goal.resources
                    or anchor.duration_s != goal.duration_s or anchor.parameters != goal.parameters):
                raise PlannerError('ASSIGNMENT_UNSUPPORTED', 'Закреплённое действие должно совпадать с простой целью')
            wanted = preferred.get(goal.name, old[goal.name].start_s if goal.name in old else slots[0])
            for col, start in enumerate(slots):
                allowed = ((anchor is not None and start == anchor.start_s) or (anchor is None and start >= past))
                allowed = allowed and (not goal.windows or any(
                    window.start_s <= start and start + goal.duration_s <= window.end_s for window in goal.windows))
                if allowed:
                    matrix[row, col] = abs(start - wanted)
        candidate.diagnostics['assignment'] = {'algorithm': 'scipy.optimize.linear_sum_assignment',
            'cost_unit': 's', 'cost_s': None, 'assignment_feasible': False,
            'rows': len(goals), 'columns': len(slots)}
        try:
            if len(goals) > len(slots):
                raise ValueError('More mandatory goals than slots')
            rows, columns = linear_sum_assignment(matrix)
        except ValueError:
            candidate.actions = [action.clone() for action in fixed.values()]
            candidate.status = 'INFEASIBLE'
            candidate.violations = [Violation(name='assignment-infeasible', code='ASSIGNMENT_INFEASIBLE',
                message='Нет полного назначения на заданных интервалах; другие времена не исследованы')]
            return candidate
        self._check_control()
        for row, col in zip(rows, columns):
            goal = goals[int(row)]
            action = fixed.get(goal.name)
            candidate.actions.append(action.clone() if action is not None else Action(
                name=old[goal.name].name if goal.name in old else f'assignment-{goal.name}',
                goal_id=goal.name, kind=goal.kind, target_id=goal.target_id, start_s=slots[int(col)],
                duration_s=goal.duration_s, resources=list(goal.resources), parameters=deepcopy(goal.parameters)))
        candidate.actions.sort(key=lambda action: (action.start_s, action.name))
        candidate.diagnostics['assignment'].update(assignment_feasible=True, cost_s=float(matrix[rows, columns].sum()))
        return self.check(candidate, twin=self.twin)

    def repair(self, schedule, feedback):
        """Повторить назначение, сохранив прошлое и locked; динамику проверить заново.

        Для модели с новыми физическими условиями сначала измените snapshot.
        Произвольные запреты из feedback этот ограниченный пример не переводит
        в матрицу: они сохраняются для диагностики, исходный L3 вызывается снова.
        """
        result = self.plan(intent_from_schedule(schedule, name='assignment-repair'))
        result.parent_ref = schedule.name
        result.diagnostics['repair_feedback_codes'] = [item.code for item in feedback.violations]
        return result


def example_intent(*, seed=42):
    """Два скана одной учебной области неба; три возможных интервала, наука выключена."""
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(seed=seed, scan_count=2)
    intent.name = WORKFLOW
    intent.scenario.horizon_s = 360.
    intent.scenario.profile.scheduler = WORKFLOW
    intent.scenario.config['external_assignment'] = {
        'slots_s': [60., 180., 300.], 'slot_duration_s': 30.,
        'preferred_start_s': {'scan-0': 60., 'scan-1': 180.}}
    for goal in intent.goals.get_items():
        goal.target_id = 'source-0'
        goal.windows = [TimeWindow(name='visible-window', start_s=60., end_s=330.)]
    return intent


def register_engines(registry, *, artifact_store=None, project_id=None):
    registry.register(ScipySlotScheduler())


def prepare_workflow(name, source, operation, attributes, configuration):
    if name != WORKFLOW or configuration is not None:
        raise PlannerError('SCENARIO_INPUT', 'Используйте параметры операций и вход ExperimentIntent')
    return [(operation or 'evaluate', attributes)]


def application_plugin():
    """Устанавливаемое расширение, обнаруживаемое обычным дочерним worker."""
    return ApplicationPlugin(name=WORKFLOW, register_engines=register_engines,
        examples={WORKFLOW: ExampleTemplate(title='Назначение сканов через SciPy', factory=example_intent,
            instruction='Два обязательных скана; независимая проверка антенного движения.')},
        scenario_workflows={WORKFLOW: ScenarioWorkflow(input_type=ExperimentIntent, prepare=prepare_workflow)})


def example_planner():
    """Создать проект через публичный API; установка entry point здесь необязательна."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from mission_planner.scenarios.builtin import application_plugin as builtins
    intent = example_intent()
    project = MissionProject(name='external-assignment')
    project.add_item(intent)
    return MissionPlanner(project, plugins=(builtins(), application_plugin())), intent


if __name__ == '__main__':
    planner, intent = example_planner()
    result = planner.evaluate(intent)
    print({'feasible': result.feasible, 'science': result.science,
           'starts_s': [action.start_s for action in result.schedule.actions],
           'assignment': result.schedule.diagnostics['assignment']})
    if not result.feasible:
        raise SystemExit(2)
