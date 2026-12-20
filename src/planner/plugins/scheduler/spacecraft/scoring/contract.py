"""Spacecraft §22: явные единицы, масштабы и состав программ для предпочтений L2.

SVLBI использует общие ресурсные предпочтения КА; его uv/roll-предпочтения
объявляются отдельно. Этот контракт не является универсальной моделью прибора.
"""

from planner.errors import PlannerError
from planner.physics.units import convert_value
from planner.ports.schema import finite_number


METRICS = {
    'total_slew_time_s': ('s', 'minimize'),
    'wheel_momentum_growth_nms': ('N m s', 'minimize'),
    'dump_count': ('1', 'minimize'),
    'minimum_battery_reserve_margin_ah': ('A h', 'maximize'),
    'minimum_memory_free_bytes': ('byte', 'maximize'),
    'downlink_busy_time_s': ('s', 'minimize'),
    'program_fragmentation': ('1', 'minimize'),
    'missed_observation_priority': ('1', 'minimize'),
    'minimum_locked_slack_s': ('s', 'maximize'),
    'instrument_mode_switches': ('1', 'minimize'),
}


def _finite(value, *, minimum=0., strict=False):
    return (finite_number(value)
            and (value > minimum if strict else value >= minimum))


def validate(scenario, goals):
    """Разобрать политику до сетки GDS/физических вызовов; без скрытых весов."""
    raw = scenario.config.get('scheduling_preferences')
    if raw is None:
        return None
    def fail(message):
        raise PlannerError('SCHEDULING_PREFERENCES_INVALID', message)
    if scenario.scenario not in {'spacecraft', 'svlbi'}:
        fail('Политика ресурсов КА требует spacecraft/svlbi')
    if (not isinstance(raw, dict) or set(raw) - {'rules', 'programs', 'class_targets', 'mode_paths',
                                               'max_evaluations', 'cache_entries'}):
        fail('Неизвестные поля политики предпочтений L2')
    for key in ('max_evaluations', 'cache_entries'):
        if type(raw.get(key)) is not int or raw[key] <= 0:
            fail(f'{key}: задайте положительное целое число')
    by_id = {goal.name: goal for goal in goals}
    classes = {goal.kind for goal in goals if goal.parameters.get('produces_observations')}
    targets = raw.get('class_targets', {})
    if (not isinstance(targets, dict) or set(targets) - classes
            or any(not _finite(value) or value > 1 for value in targets.values())):
        fail('class_targets: укажите целевую долю от 0 до 1 для каждого известного класса наблюдений')
    available = METRICS | {f'class_completion_deficit:{kind}': ('1', 'minimize') for kind in targets}
    rules = raw.get('rules')
    if not isinstance(rules, list) or not rules:
        fail('Нужен непустой список rules с metric, weight и scale')
    normalized, selected = [], set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {'metric', 'weight', 'scale'}:
            fail('Каждое правило требует только metric, weight и scale')
        name, scale = rule['metric'], rule['scale']
        if not isinstance(name, str) or name not in available or name in selected:
            fail('Нужны различные известные метрики; для класса сначала задайте class_targets')
        if not _finite(rule['weight'], strict=True):
            fail('weight должен быть конечным положительным числом; отключённое правило удалите')
        if not isinstance(scale, dict) or set(scale) != {'value', 'unit'}:
            fail('scale требует value и unit')
        unit, direction = available[name]
        number = convert_value(scale['value'], scale['unit'], unit, field=name)
        if number <= 0:
            fail('Масштаб должен быть положительным')
        normalized.append({'metric': name, 'weight': float(rule['weight']), 'scale': number,
                           'unit': unit, 'direction': direction})
        selected.add(name)
    programs = raw.get('programs', {})
    if not isinstance(programs, dict):
        fail('programs должен содержать именованные группы целей')
    for name, group in programs.items():
        if (not isinstance(name, str) or not name or not isinstance(group, dict)
                or set(group) != {'goal_ids', 'maximum_gap_s'} or not _finite(group['maximum_gap_s'])):
            fail('Программа требует goal_ids и конечный неотрицательный maximum_gap_s')
        ids = group['goal_ids']
        if (not isinstance(ids, list) or not ids or any(not isinstance(key, str) or key not in by_id for key in ids)
                or len(set(ids)) != len(ids) or any(not by_id[key].parameters.get('produces_observations') for key in ids)):
            fail('Программа содержит различные известные цели наблюдений')
    if 'program_fragmentation' in selected and not programs:
        fail('Для program_fragmentation явно задайте programs')
    paths = raw.get('mode_paths', [])
    if (not isinstance(paths, list) or any(not isinstance(path, list) or not path
            or any(not isinstance(key, str) or not key for key in path) for path in paths)
            or len({tuple(path) for path in paths}) != len(paths)):
        fail('mode_paths: различные непустые пути полей внутри parameters')
    if 'instrument_mode_switches' in selected and not paths:
        fail('Для instrument_mode_switches явно задайте mode_paths')
    if 'instrument_mode_switches' in selected:
        for goal in goals:
            if goal.parameters.get('produces_observations'):
                for path in paths:
                    mode_value(goal.parameters, path)
    return {**raw, 'rules': normalized, 'programs': programs, 'class_targets': targets, 'mode_paths': paths}


def mode_value(parameters, path):
    """Отсутствующее значение не является выключенным или прежним режимом."""
    current = parameters
    for key in path:
        if not isinstance(current, dict) or key not in current:
            raise PlannerError('INSTRUMENT_MODE_UNDEFINED', 'Не задано поле режима', path=path)
        current = current[key]
    return current
