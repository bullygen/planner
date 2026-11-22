"""Apply the existing antenna drive model to synchronized space–ground observations."""
from planner.domain import EngineProfile, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate
from planner.errors import PlannerError


def ground_drive_trace(schedule, driver):
    """Use the same scan IDs, targets and epochs as SOAP. No second scheduling pass."""
    scene = schedule.scenario
    config = scene.config
    setting = config['ground_drive']
    if (not isinstance(setting,dict) or setting.get('engine') != 'antenna' or scene.scenario != 'svlbi'
            or setting.get('profile','continuous-tracking-v3') != 'continuous-tracking-v3'):
        raise PlannerError('GROUND_DRIVE_INVALID','Для совместного сеанса укажите модель привода antenna')
    stations = config['stations']
    mechanical = ('initial_state','az_limits_deg','el_limits_deg','max_az_speed_deg_s','max_el_speed_deg_s',
                  'az_acceleration_deg_s2','el_acceleration_deg_s2','settle_s')
    known = {station['station_id'] for station in stations}
    delays = config.get('science',{}).get('delay_model',{}).get('stations',{})
    for station in stations:
        sid = station['station_id']
        if (any(key not in station for key in mechanical) or station.get('drive_mount') != 'AZEL'
                or sid in delays and delays[sid].get('mount') != 'AZEL'):
            raise PlannerError('GROUND_DRIVE_INVALID','Для этой кинематики нужны механические входы и монтировка Az–El',station=sid)
    from planner.plugins.scheduler.spacecraft.interferometry_calibration import resolved_sources
    native = ScenarioSnapshot(name='ground-drives',scenario='antennaarray',epoch_utc=scene.epoch_utc,
        horizon_s=scene.horizon_s,time_quantum_s=scene.time_quantum_s,frame=scene.frame,seed=scene.seed,
        sandbox=scene.sandbox,profile=EngineProfile(name='ground-drives',twin='antenna'),
        config={'stations':stations,'sources':list(resolved_sources(scene).values()),'eop':config['eop'],
                'geometry_step_s':config['geometry_step_s'],'minimum_stations_per_science_scan':1,'sample_axis_rates':True})
    goals, actions = Goals(name='ground-scans'), []
    for action in schedule.actions:
        if action.kind not in ('science_scan','calibration_scan'):
            continue
        members = action.parameters.get('ground_station_ids')
        if (not isinstance(members,list) or not members or any(not isinstance(sid,str) for sid in members) or not set(members)<=known or len(set(members))!=len(members)):
            raise PlannerError('GROUND_DRIVE_INVALID','У скана должны быть явно назначены наземные станции',action=action.name)
        local = action.clone()
        local.resources = list(members)
        local.parameters = {}
        goals.add(ObservationGoal(name=local.goal_id,kind=local.kind,target_id=local.target_id,
                                  resources=local.resources,duration_s=local.duration_s))
        actions.append(local)
    projection = ScheduleCandidate(name='ground-'+schedule.name, scenario=native, goals=goals,actions=actions)
    errors, trace, states, completed = driver.drive_trace(projection)
    for row in trace:
        row['table'] = 'ground_drive'
    return errors, trace, states, {row.name for row in completed}
