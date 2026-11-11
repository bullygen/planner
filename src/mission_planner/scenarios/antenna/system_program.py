"""Общие наблюдения → совместные сканы одной подготовленной антенной сети."""
from mission_planner.domain import Goals, ObservationGoal, TimeWindow
from mission_planner.errors import PlannerError

# Указанные поля сохраняются целиком. Расширение поддерживаемых входов требует
# проверки, не содержат ли они ссылок на прежние goals/исполненные действия.
CONFIGURATION_FIELDS = {
    'description', 'sources', 'stations', 'eop', 'minimum_stations_per_science_scan',
    'legacy_two_station_mode', 'scan_duration_range_s', 'geometry_step_s', 'constraints',
    'target_observations_per_day', 'observation_unit', 'data_latency', 'gds',
    'planning_metrics', 'objectives', 'science', 'max_gds_grid_cells', 'module_parameters',
    'suitability_time_scale_s', 'antenna_windows',
}


def prepare_antenna_program(source, context):
    """Заменить прежние цели общими наблюдениями, сохранив физические параметры.

    Антенна здесь сама является наблюдательным прибором; отдельный приёмник
    с монтажом/радиолинией требует собственного поддерживаемого отображения.
    """
    system, config = context.system, source.scenario.config
    if source.initial_schedule is not None or source.blocks or source.decisions:
        raise PlannerError('SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED', 'Нужен вход без прежних решений, расписаний и блоков')
    if system['mounts']:
        raise PlannerError('SYSTEM_PROGRAM_UNSUPPORTED', 'Этот компилятор использует антенну как единый прибор без отдельных размещений')
    unknown = set(config) - CONFIGURATION_FIELDS
    if unknown or config.get('constraints') or config.get('science', {}).get('failed_scans'):
        raise PlannerError('SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED',
            'Нужна явная поддержка дополнительных настроек и правил прежней программы', fields=sorted(unknown))
    stations = {row['station_id'] for row in config['stations']}
    sources = {row['source_id'] for row in config['sources']}
    goals = Goals(name='system-observations')
    for observation in system['observations']:
        target = context.object_id(observation['target_id'])
        if not target.startswith('source:') or target[7:] not in sources:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Цель должна быть источником этого входа сети')
        resources = []
        for instrument in observation['instrument_ids']:
            local = context.object_id(instrument)
            if not local.startswith('station:') or local[8:] not in stations:
                raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Участник должен быть наблюдательной антенной этого входа')
            resources.append(local[8:])
        start, end = observation['window_s']
        goals.add(ObservationGoal(name=observation['id'], target_id=target[7:], kind='science_scan',
            duration_s=observation['duration_s'], resources=resources,
            windows=[TimeWindow(name='allowed', start_s=start, end_s=end)], optional=False))
    from mission_planner.scenarios.antenna.system_transfers import prepare_transfers
    prepare_transfers(source, context, goals)
    intent = source.clone()
    intent.goals = goals
    intent.decisions = {}
    intent.initial_schedule = None
    intent.blocks = []
    return context.result(intent)
