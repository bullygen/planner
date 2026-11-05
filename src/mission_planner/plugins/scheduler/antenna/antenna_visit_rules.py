"""L2 antennaarray: точные правила порядка сетевых сканов, без ресурсов КА.

Одна реализация для GDS, ручной проверки и repair с неизменяемой историей.
Пороги — явно заданная политика сеанса, не приближение информации Фишера.
Сектор задаётся источниками либо ячейками HEALPix ICRF, без плотной карты неба.
"""

from dataclasses import dataclass
from itertools import chain
import math

from mission_planner.errors import PlannerError


@dataclass(frozen=True)
class VisitRule:
    name: str
    members: frozenset
    minimum_s: float | None
    maximum_s: float | None
    maximum_consecutive: int | None
    horizon_edges: bool


@dataclass(frozen=True)
class ScanVisit:
    name: str
    source_id: str
    start_s: float


def compile_visit_rules(scenario, *, selected_source_ids=None):
    """Проверить политику до компиляции матрицы GDS; классифицировать источники."""
    records = [r for r in scenario.config.get('constraints', []) if r.get('expression', {}).get('kind') == 'antenna_visit']
    if not records:
        return ()
    if scenario.scenario != 'antennaarray':
        raise PlannerError('CONSTRAINT_SCENARIO_MISMATCH', 'antenna_visit относится только к наземной антенной сети')
    from mission_planner.physics.units import convert_value
    sources = {s['source_id']: s for s in scenario.config['sources']}
    selected = set(sources) if selected_source_ids is None else set(selected_source_ids)
    if selected - sources.keys():
        raise PlannerError('ANTENNA_VISIT_INVALID', 'Посещение ссылается на неизвестный источник')
    rules, names = [], set()
    for record in records:
        name = record.get('name')
        expression = record['expression']
        if not isinstance(name, str) or not name or name in names or record.get('kind') != 'hard':
            raise PlannerError('ANTENNA_VISIT_INVALID', 'Нужны уникальное имя и kind=hard для правила посещений')
        if not scenario.sandbox and record.get('approval_state') != 'released':
            raise PlannerError('CONSTRAINT_UNRELEASED', 'Production допускает только утверждённые правила посещений')
        names.add(name)
        allowed = {'kind', 'source_ids', 'sky_pixels', 'min_revisit_s', 'max_revisit_s', 'max_consecutive', 'include_horizon_edges'}
        if set(expression) - allowed or not {'min_revisit_s', 'max_revisit_s', 'max_consecutive'} & expression.keys():
            raise PlannerError('ANTENNA_VISIT_INVALID', 'Неизвестные поля или отсутствуют пределы правила посещений')
        if ('source_ids' in expression) == ('sky_pixels' in expression):
            raise PlannerError('ANTENNA_VISIT_INVALID', 'Задайте ровно один селектор: source_ids или sky_pixels')
        if 'source_ids' in expression:
            members = expression['source_ids']
            if (not isinstance(members, list) or not members or any(not isinstance(s, str) for s in members)
                    or len(set(members)) != len(members) or set(members) - sources.keys()):
                raise PlannerError('ANTENNA_VISIT_INVALID', 'Нужен непустой список уникальных источников каталога')
            members = frozenset(members)
        else:
            members = _sky_members(expression['sky_pixels'], sources, selected)
        times = {}
        for key in ('min_revisit_s', 'max_revisit_s'):
            times[key] = None
            if key in expression:
                value = convert_value(expression[key], record.get('units', {}).get(key), 's', field=key)
                if value < 0 or key == 'max_revisit_s' and value == 0:
                    raise PlannerError('ANTENNA_VISIT_INVALID', 'Нужны min_revisit_s ≥ 0 и max_revisit_s > 0')
                times[key] = value
        if all(v is not None for v in times.values()) and times['min_revisit_s'] > times['max_revisit_s']:
            raise PlannerError('ANTENNA_VISIT_INVALID', 'Минимальный revisit превышает максимальный')
        consecutive = expression.get('max_consecutive')
        if 'max_consecutive' in expression:
            if type(consecutive) is not int or consecutive < 1:
                raise PlannerError('ANTENNA_VISIT_INVALID', 'max_consecutive должен быть положительным целым')
            if convert_value(1, record.get('units', {}).get('max_consecutive'), '1', field='max_consecutive') != 1:
                raise PlannerError('ANTENNA_VISIT_INVALID', 'Число сканов задаётся в единице 1')
        edges = expression.get('include_horizon_edges', False)
        if type(edges) is not bool or edges and times['max_revisit_s'] is None:
            raise PlannerError('ANTENNA_VISIT_INVALID', 'include_horizon_edges — bool, требующий max_revisit_s')
        rules.append(VisitRule(name, members, times['min_revisit_s'], times['max_revisit_s'], consecutive, edges))
    return tuple(rules)


def _sky_members(selector, sources, selected):
    """Статические ячейки ICRF/NESTED; память не зависит от 12*nside²."""
    if not isinstance(selector, dict) or set(selector) != {'nside', 'pixel_ids'}:
        raise PlannerError('ANTENNA_VISIT_INVALID', 'sky_pixels содержит только nside и pixel_ids HEALPix NESTED/ICRF')
    nside, pixels = selector['nside'], selector['pixel_ids']
    if type(nside) is not int or not 1 <= nside <= 2**29 or nside & (nside - 1):
        raise PlannerError('ANTENNA_VISIT_INVALID', 'Нужен поддерживаемый HEALPix nside — степень двойки')
    if (not isinstance(pixels, list) or not pixels or any(type(p) is not int or not 0 <= p < 12*nside*nside for p in pixels)
            or len(set(pixels)) != len(pixels)):
        raise PlannerError('ANTENNA_VISIT_INVALID', 'Нужны уникальные номера ячеек указанного HEALPix nside')
    from astropy import units as u
    from astropy_healpix import HEALPix
    from mission_planner.physics.astrometry.geometry import source_coordinates
    grid, selected_pixels = HEALPix(nside=nside, order='nested'), set(pixels)
    members = set()
    for key in selected:
        ra, dec = source_coordinates(sources[key])
        if int(grid.lonlat_to_healpix(ra*u.rad, dec*u.rad)) in selected_pixels:
            members.add(key)
    return frozenset(members)


def visits_from_actions(actions):
    """Один сетевой science_scan — одно посещение, независимо от числа baseline."""
    return [ScanVisit(a.name, a.target_id, a.start_s) for a in actions if a.kind == 'science_scan']


def sequence_issues(rules, visits, horizon_s):
    """Проверить реальные соседние посещения, не фиксируя порядок заранее.

Разрывы измеряются start-to-start. Края сеанса ограничивают только max gap;
min gap не применяется к виртуальным точкам 0 и horizon_s. Один результат
на длинную непрерывную серию не создаёт квадратичную копию списка участников.
"""
    ordered = sorted(visits, key=lambda visit: (visit.start_s, visit.name))
    for rule in rules:
        selected = [v for v in ordered if v.source_id in rule.members]
        gaps = [(a.start_s, b.start_s, [a.name, b.name], False) for a, b in zip(selected, selected[1:])]
        if rule.horizon_edges:
            if selected:
                gaps.extend([(0., selected[0].start_s, [selected[0].name], True),
                             (selected[-1].start_s, horizon_s, [selected[-1].name], True)])
            else:
                gaps.append((0., horizon_s, [], True))
        for begin, end, names, edge in gaps:
            gap = end - begin
            # Только погрешность представления/вычитания binary64, без
            # инженерного запаса или произвольного допуска в секундах.
            def below(value, limit):
                return value < limit - 4 * math.ulp(max(abs(begin), abs(end), abs(limit)))
            def above(value, limit):
                return value > limit + 4 * math.ulp(max(abs(begin), abs(end), abs(limit)))
            for code, failed, limit in (
                ('ANTENNA_REVISIT_MIN', not edge and rule.minimum_s is not None and below(gap, rule.minimum_s), rule.minimum_s),
                ('ANTENNA_REVISIT_MAX', rule.maximum_s is not None and above(gap, rule.maximum_s), rule.maximum_s)):
                if failed:
                    yield {'rule': rule.name, 'code': code, 'activity_ids': names, 'time_range': [begin, end],
                           'observed': {'value': gap, 'unit': 's'}, 'limit': {'value': limit, 'unit': 's'},
                           'repair_scope': 'participants' if code.endswith('MIN') else 'members',
                           'message': f'Правило «{rule.name}»: нарушен интервал между посещениями'}
        if rule.maximum_consecutive is not None:
            run = []
            # Виртуальная последняя строка завершает последнюю серию.
            for visit in chain(ordered, (None,)):
                if visit is not None and visit.source_id in rule.members:
                    run.append(visit)
                    continue
                if len(run) > rule.maximum_consecutive:
                    yield {'rule': rule.name, 'code': 'ANTENNA_SECTOR_CONSECUTIVE', 'activity_ids': [v.name for v in run],
                           'time_range': [run[0].start_s, run[-1].start_s], 'observed': {'value': len(run), 'unit': '1'},
                           'limit': {'value': rule.maximum_consecutive, 'unit': '1'}, 'repair_scope': 'all',
                           'message': f'Правило «{rule.name}»: слишком много последовательных сканов одного сектора'}
                run = []


def schedule_visit_violations(schedule):
    """Проверить будущее вместе с исполненной историей, включая границы repair."""
    from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
    from mission_planner.domain.models import Violation
    actions = schedule.actions
    if schedule.scenario.scenario == 'antennaarray':
        actions = [*completed_history_actions(schedule.scenario), *actions]
    visits = visits_from_actions(actions)
    rules = compile_visit_rules(schedule.scenario, selected_source_ids={v.source_id for v in visits})
    return [Violation(name=f'antenna-visit-{index}', code=issue['code'], message=issue['message'],
        activity_ids=issue['activity_ids'], time_range=issue['time_range'], observed=issue['observed'], limit=issue['limit'],
        causal_tags=['constraint:'+issue['rule']])
        for index, issue in enumerate(sequence_issues(rules, visits, schedule.scenario.horizon_s))]
