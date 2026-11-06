"""L2 antennaarray: n-арные правила посещений в native поиске и repair GDS.

Callback получает полный текущий кандидат, а не кэшированную пару переходов.
Память линейна по числу сканов; в state привода не копируется весь каталог.
Физику, единицы и научные метрики этот адаптер не подменяет.
"""

from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import compile_visit_rules
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import sequence_issues
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import ScanVisit
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import visits_from_actions
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.statistics import count_gds


def install_visit_validator(problem, scenario, goals, *, origin_s=0., quantum_s=None, window=None):
    """Сохранённые действия до/после окна и completed history входят в правило."""
    if not any(r.get('expression', {}).get('kind') == 'antenna_visit' for r in scenario.config.get('constraints', [])):
        return
    from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
    fixed = completed_history_actions(scenario) if scenario.scenario == 'antennaarray' else []
    if window:
        fixed.extend(a for a in window.preserved if a.goal_id not in window.local_goals())
    fixed_visits = tuple(visits_from_actions(fixed))
    selected = {g.target_id for g in goals if g.kind == 'science_scan'} | {v.source_id for v in fixed_visits}
    rules = compile_visit_rules(scenario, selected_source_ids=selected)
    if not hasattr(problem, 'set_schedule_validator'):
        raise PlannerError('GDS_CAPABILITY_MISSING', 'Для правил посещений нужен закреплённый GDS с set_schedule_validator')
    import gds
    quantum = scenario.time_quantum_s if quantum_s is None else quantum_s
    indices = {g.name: index for index, g in enumerate(goals)}
    members = {r.name: [i for i, g in enumerate(goals) if g.kind == 'science_scan' and g.target_id in r.members] for r in rules}
    all_scans = [i for i, g in enumerate(goals) if g.kind == 'science_scan']

    def validate(placements):
        count_gds(schedule_validator_calls=1)
        visits = list(fixed_visits)
        for place in placements:
            goal = goals[place.action]
            if not place.omitted and goal.kind == 'science_scan':
                visits.append(ScanVisit(goal.name, goal.target_id, origin_s + place.start * quantum))
        answer = []
        for issue in sequence_issues(rules, visits, scenario.horizon_s):
            violation = gds.Violation()
            violation.kind, violation.message = issue['code'], issue['message']
            affected = {indices[name] for name in issue['activity_ids'] if name in indices}
            # Разрыв можно чинить вставкой optional посещения; серию сектора —
            # вставкой другого направления. Участники repair включают эти цели.
            if issue['repair_scope'] == 'members':
                affected.update(members[issue['rule']])
            elif issue['repair_scope'] == 'all':
                affected.update(all_scans)
            violation.actions = sorted(affected)
            # Абсолютные интервалы сохранённой истории могут быть вне локальной
            # сетки. Подробный independent checker публикует их в SI-секундах.
            violation.begin = violation.end = -1
            violation.magnitude = 1.
            answer.append(violation)
        return answer
    problem.set_schedule_validator(validate, 'antenna-visits-1.0')
