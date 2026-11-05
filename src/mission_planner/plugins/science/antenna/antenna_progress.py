"""Antennaarray L4: хронология результата сканов, отдельно от covariance ПВЗ.

Сетевой scan учитывается один раз, baseline delays — по фактическим записям
L4. Отсутствие пригодных данных не приписывает отказ ни одному приводу.
"""

from collections import Counter, defaultdict

from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
from mission_planner.errors import PlannerError


def observation_progress(execution, records):
    """Сохранить компактные scan rows для графиков без повторной симуляции.

    Неисполненные сканы привязаны к времени плана; это не измеренный момент
    отказа. Восстановленная история входит ровно один раз, как в speed metrics.
    """
    scenario = execution.schedule.scenario
    physical = {a.name:a for a in execution.executed_actions if a.kind == 'science_scan'}
    planned = [a for a in [*completed_history_actions(scenario), *execution.schedule.actions] if a.kind == 'science_scan']
    counts = Counter(row['scan_id'] for row in records)
    if len({a.name for a in planned}) != len(planned) or not counts.keys() <= physical.keys():
        raise PlannerError('ANTENNA_PROGRESS_INVALID', 'Нужны уникальные сканы плана и данные только исполненных сканов')
    if not counts.keys() <= {a.name for a in planned}:
        raise PlannerError('ANTENNA_PROGRESS_INVALID', 'Измерения ссылаются на неизвестный плану скан')
    rows=[]
    for action in planned:
        actual=physical.get(action.name)
        row={'scan_id':action.name,'source_id':action.target_id,'start_s':action.start_s,
             'end_s':actual.get_end_s() if counts[action.name] else action.get_end_s(),
             'station_ids':list(actual.resources if actual is not None else action.resources),
             'baseline_delays':counts[action.name], 'successful':counts[action.name]>0,
             'physically_executed':actual is not None}
        rows.append(row)
    rows.sort(key=lambda r:(r['end_s'],r['scan_id']))
    # Та же мера объединения, что у observation_speed: одновременные сканы
    # и движения разных станций не умножают время сети.
    events=defaultdict(lambda:[0,0]);events[0.];events[scenario.horizon_s]
    def interval(a,b,kind):
        a,b=max(0.,a),min(scenario.horizon_s,b)
        if a<b:events[a][kind]+=1;events[b][kind]-=1
    for key,action in physical.items():
        interval(action.start_s,action.get_end_s(),0)
        if counts[key]:interval(action.start_s,action.get_end_s(),1)
    for row in getattr(execution,'telemetry',[]):
        if row.get('action_id') in physical and 'slew_duration_s' in row:
            interval(row['slew_start_s'],row['slew_start_s']+row['slew_duration_s'],0)
    busy=science=previous=0.;active=[0,0];time_curve=[]
    for time in sorted(events):
        dt=time-previous;busy+=dt*(active[0]>0);science+=dt*(active[1]>0)
        time_curve.append({'time_s':time,'busy_s':busy,'idle_s':time-busy,'science_s':science})
        active=[a+b for a,b in zip(active,events[time])];previous=time
    return {'schema_version':'antenna-progress-1.0','horizon_s':scenario.horizon_s,'scans':rows,
            'network_time':time_curve,
            'time_semantics':'Данные доступны после завершения скана; сканы без данных показаны во времени плана'}
