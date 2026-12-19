"""Независимые фабрики для своих опытов. Стандартную программу задаёт world.py."""

from planner import World
from planner.domain import ExperimentIntent, Goals, ObservationGoal
from planner.errors import PlannerError
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument
from planner.presets.geodesy import DIRECTIONS, STATIONS, geodetic_network


EPOCH = '2014-04-23T13:00:00Z'


def make_intent(ephemeris_path=None, eop_path=None, *, file_refs=None, seed=42, scan_count=4, source_order=(0,1,2,3), cadence_s=160., settle_s=2.):
    """Подготовить физический вход без вычисления расписания или задержек."""
    # EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
    if type(scan_count) is not int or scan_count < 1:
        raise PlannerError('EXAMPLE_SCAN_COUNT', 'Число сканов должно быть положительным целым')
    # Координаты трёх станций и четырёх источников каталожные. Часы и механика приводов учебные.
    objective = {'name':'ut1_uncertainty','source':'science','metric':'sigma_ut1_s','direction':'min','unit':'s'}
    scene, provenance = geodetic_network(STATIONS, DIRECTIONS, epoch=EPOCH,
        horizon_s=cadence_s * scan_count, settle_s=settle_s, objective=objective,
        ephemeris_path=ephemeris_path, eop_path=eop_path, file_refs=file_refs, seed=seed)
    sources = scene.config['sources']
    station_names = [station['station_id'] for station in scene.config['stations']]
    goals=Goals(name='geodetic-scans')
    for i in range(scan_count):
        goals.add(ObservationGoal(name=f'scan-{i+1}',target_id=sources[source_order[i%len(source_order)]]['source_id'],
                  kind='science_scan',duration_s=25.,resources=station_names,
                  parameters={'instrument_ids':['feed-'+sid for sid in station_names]}))
    intent=ExperimentIntent(name='earth-rotation-session',scenario=scene,goals=goals,seed=seed)
    for sid in station_names:
        intent=attach_observing_instrument(intent,instrument_id='feed-'+sid,title='Приёмник '+sid,
            carrier_id=sid,position_m=[0.,0.,0.],quaternion_wxyz=[1.,0.,0.,0.],
            observation_contract={'available':True,'unavailable':[],'exclusive_resources':['front-end']})
    intent.provenance.update(**provenance,
        observables='simulated network delays', drive_and_noise='synthetic', correlation_latency='unknown')
    return intent


def make_world(intent):
    """Связать три антенны, три отдельных приёмника и цели одной общей программы."""
    world = World('network-world', title='Наземный интерферометр', model=intent)
    receivers = {}
    for station in intent.scenario.config['stations']:
        carrier = world.station(station['station_id'])
        feed = 'feed-' + carrier.name
        receivers[feed] = world.mount(feed, on=carrier)
    targets = {s['source_id']: world.source(s['source_id']) for s in intent.scenario.config['sources']}
    for goal in intent.goals.get_items():
        feeds = [receivers[name] for name in goal.parameters['instrument_ids']]
        world.observe(targets[goal.target_id], with_instrument=feeds, exposure=goal.duration_s, name=goal.name)
    return world.build()
