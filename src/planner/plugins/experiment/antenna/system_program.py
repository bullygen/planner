"""Составить совместные сканы подготовленной антенной сети по программе наблюдений."""
from planner.domain import Goals, ObservationGoal
from planner.errors import PlannerError
from planner.runtime.system.timing import request_windows

# Указанные поля сохраняются целиком. Расширение поддерживаемых входов требует
# проверки, не содержат ли они ссылок на прежние goals/исполненные действия.
CONFIGURATION_FIELDS = {
    'description', 'sources', 'stations', 'eop', 'minimum_stations_per_science_scan',
    'scan_duration_range_s', 'geometry_step_s', 'constraints',
    'target_observations_per_day', 'observation_unit', 'data_latency', 'gds',
    'planning_metrics', 'objectives', 'science', 'max_gds_grid_cells', 'module_parameters',
    'training_module', 'suitability_time_scale_s', 'antenna_windows', 'system_instruments', 'sample_axis_rates',
}


def prepare_antenna_program(source, context):
    """Заменить прежние цели общими наблюдениями, сохранив физические параметры.

    Явные приборы используют общий привод носителя. Прежние входы без
    system_instruments сохраняют объединённую роль станции.
    """
    system, config = context.system, source.snapshot.config
    if source.initial_schedule is not None or source.blocks or source.decisions:
        raise PlannerError('SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED', 'Нужен вход без прежних решений, расписаний и блоков')
    explicit = 'system_instruments' in config
    if system['mounts'] and not explicit:
        raise PlannerError('SYSTEM_PROGRAM_UNSUPPORTED', 'Этот компилятор использует антенну как единый прибор без отдельных размещений')
    unknown = set(config) - CONFIGURATION_FIELDS
    if unknown or config.get('constraints') or config.get('science', {}).get('failed_scans'):
        raise PlannerError('SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED',
            'Нужна явная поддержка дополнительных настроек и правил прежней программы', fields=sorted(unknown))
    stations = {row['station_id'] for row in config['stations']}
    sources = {row['source_id'] for row in config['sources']}
    from planner.plugins.experiment.antenna.instruments import (
        check_mount,
        instrument_definitions,
        selected_instruments,
    )
    instruments = instrument_definitions(source)
    mounted = {}
    for mount in system['mounts']:
        local = context.object_id(mount['instrument_id'])
        carrier = context.object_id(mount['carrier_id'])
        if (not local.startswith('instrument:') or local[11:] not in instruments
                or carrier != 'station:' + instruments[local[11:]]['carrier_id']):
            raise PlannerError('SYSTEM_PROGRAM_MOUNT_UNSUPPORTED', 'Прибор должен быть размещён на заявленной антенне')
        check_mount(instruments[local[11:]], mount)
        mounted[mount['instrument_id']] = local[11:]
    goals = Goals(name='system-observations')
    for observation in system['observations']:
        target = context.object_id(observation['target_id'])
        if not target.startswith('source:') or target[7:] not in sources:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Цель должна быть источником этого входа сети')
        resources, ids = [], []
        for instrument in observation['instrument_ids']:
            local = context.object_id(instrument)
            if explicit:
                if instrument not in mounted or local != 'instrument:' + mounted[instrument]:
                    raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Нужен отдельный объявленный и размещённый прибор')
                identity = mounted[instrument]
                ids.append(identity)
                carrier = instruments[identity]['carrier_id']
                if carrier not in resources:
                    resources.append(carrier)
                continue
            if not local.startswith('station:') or local[8:] not in stations:
                raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Участник должен быть наблюдательной антенной этого входа')
            resources.append(local[8:])
        parameters = {'instrument_ids': ids} if explicit else {}
        if explicit:
            selected_instruments(source.snapshot, parameters, resources)
        goals.add(ObservationGoal(name=observation['id'], target_id=target[7:], kind='science_scan',
            duration_s=observation['duration_s'], resources=resources, parameters=parameters,
            windows=request_windows(observation), optional=False))
    from planner.plugins.experiment.antenna.system_transfers import prepare_transfers
    prepare_transfers(source, context, goals)
    intent = source.clone()
    intent.goals = goals
    intent.decisions = {}
    intent.initial_schedule = None
    intent.blocks = []
    return context.result(intent)
