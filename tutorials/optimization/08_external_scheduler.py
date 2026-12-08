"""Отдельный L2: scipy.optimize.linear_sum_assignment и независимый антенный L3.

Учебный алгоритм назначает обязательные сканы в непересекающиеся интервалы.
Он не вызывает GDS, не интегрирует движение и не генерирует научные измерения.
"""
import math
from copy import deepcopy
from itertools import pairwise

import numpy as np
from scipy.optimize import linear_sum_assignment

from planner.runtime.extensions import ExampleTemplate
from planner.domain import Action, ExperimentIntent, Violation
from planner.errors import PlannerError
from planner.integration import Module, plugin

WORKFLOW = 'example-scipy-assignment'


import erfa
from planner.domain import (
    EngineProfile,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
)
from planner.physics.astrometry.geometry import times

def build_experiment(*, seed=42, scan_count=8):
    """Явные входы этого опыта: три антенны, четыре источника и длительность экспозиции."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def _seconds(value):
    """Принять конечное неотрицательное время в SI-секундах."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise PlannerError('ASSIGNMENT_INPUT', 'Нужно конечное неотрицательное время в секундах')
    return float(value)


def solve(intent, context):
    """Решить задачу назначения до 32 целей/интервалов и проверить всю последовательность.

    config.module_parameters[WORKFLOW] содержит slots_s, slot_duration_s и
    preferred_start_s. Сетка, окна, прошлое и закрепления ограничивают
    матрицу; ограничения движения проверяются затем выбранным L3.
    """
    context.check()
    goals = list(intent.goals.get_items())
    config = intent.scenario.config
    options = context.parameters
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
    diagnostics = {'assignment': {'algorithm': 'scipy.optimize.linear_sum_assignment',
        'cost_unit': 's', 'cost_s': None, 'assignment_feasible': False,
        'rows': len(goals), 'columns': len(slots)}}
    try:
        if len(goals) > len(slots):
            raise ValueError('More mandatory goals than slots')
        rows, columns = linear_sum_assignment(matrix)
    except ValueError:
        return context.schedule(list(fixed.values()), status='INFEASIBLE', diagnostics=diagnostics,
            violations=[Violation(name='assignment-infeasible', code='ASSIGNMENT_INFEASIBLE',
                message='Нет полного назначения на заданных интервалах; другие времена не исследованы')])
    context.check()
    actions = []
    for row, col in zip(rows, columns):
        goal = goals[int(row)]
        action = fixed.get(goal.name)
        actions.append(action.clone() if action is not None else Action(
            name=old[goal.name].name if goal.name in old else f'assignment-{goal.name}',
            goal_id=goal.name, kind=goal.kind, target_id=goal.target_id, start_s=slots[int(col)],
            duration_s=goal.duration_s, resources=list(goal.resources), parameters=deepcopy(goal.parameters)))
    actions.sort(key=lambda action: (action.start_s, action.name))
    diagnostics['assignment'].update(assignment_feasible=True, cost_s=float(matrix[rows, columns].sum()))
    return context.schedule(actions, diagnostics=diagnostics)


PARAMETERS = {'type': 'object', 'properties': {
    'slots_s': {'type': 'array', 'minItems': 1, 'maxItems': 32,
        'items': {'type': 'number', 'minimum': 0}, 'title': 'Начала интервалов', 'x-unit': 's'},
    'slot_duration_s': {'type': 'number', 'exclusiveMinimum': 0, 'title': 'Длина интервала', 'x-unit': 's'},
    'preferred_start_s': {'type': 'object', 'additionalProperties': {'type': 'number', 'minimum': 0},
        'default': {}, 'title': 'Предпочтительные начала целей', 'x-unit': 's'}},
    'required': ['slots_s', 'slot_duration_s'], 'additionalProperties': False}
scheduler_module = Module(WORKFLOW, 'L2', solve, ('antennaarray',),
    parameters=PARAMETERS, packages=('scipy', 'asc-mission-planner'))
ScipySlotScheduler = scheduler_module.engine


def example_intent(*, seed=42):
    """Два скана одной учебной области неба. Сеть проверяет исполнение каждого скана."""
    intent = build_experiment(seed=seed, scan_count=2)
    intent.name = WORKFLOW
    intent.scenario.horizon_s = 360.
    intent.scenario.profile.scheduler = WORKFLOW
    # Сетка учитывает экспозицию и время успокоения приводов. Движение
    # антенн к выбранному направлению проверит модель сети.
    exposure = max(goal.duration_s for goal in intent.goals.get_items())
    settle = max(station['settle_s'] for station in intent.scenario.config['stations'])
    quantum = intent.scenario.time_quantum_s
    duration = math.ceil((exposure + settle) / quantum) * quantum
    count = int(intent.scenario.horizon_s // duration)
    intent.scenario.config.setdefault('module_parameters', {})[WORKFLOW] = {
        'slots_s': [i * duration for i in range(1, count)], 'slot_duration_s': duration}
    for goal in intent.goals.get_items():
        goal.target_id = 'source-0'
    return intent



application_plugin = plugin(scheduler_module, name=WORKFLOW,
    examples={WORKFLOW: ExampleTemplate(title='Назначение сканов через SciPy', factory=example_intent,
        instruction='Два обязательных скана; независимая проверка антенного движения.')})


def example_planner():
    """Создать проект через публичный API; установка entry point здесь необязательна."""
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.plugins.builtin import application_plugin as builtins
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
