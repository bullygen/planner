"""Выбрать общую полосу корреляции по ошибке оценки потока."""
from planner.client.study import sweep, world_input
from pathlib import Path
from planner.world_source import load_world_project
from copy import deepcopy
import numpy as np
from planner.domain import ExperimentIntent, Goals
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import eop_values
from planner.presets.tracking import recording_cycles, set_session_horizon
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument


COMPONENTS = {
    'shared': ('РСДБ, одна станция для наблюдения и приёма', {'ground_mode': 'shared'}),
    'separate': ('РСДБ, раздельные станции наблюдения и приёма', {'ground_mode': 'separate'}),
}


def change(project, value):
    for component in ('body', 'second-body'):
        receiver = world_input(project, component).snapshot.config['system_instruments']['receiver']
        stream = receiver['observation_contract']['instrument']['recording_streams'][0]
        stream['correlation_channel']['bandwidth_hz'] = value


def score(result):
    _, execution, measurements, estimate = result
    return dict(max_flux_std_jy=estimate.metrics['max_flux_std_jy'],
                visibilities=len(measurements.records), transfers=len(execution.final_state['transfers']))


def earth_orientation(epoch, eop_path, file_refs):
    """Интерполировать C04 к эпохе; наземная геометрия и ARIADNA используют один файл."""
    from planner.presets.geodesy import c04_orientation
    orientation, _ = c04_orientation(epoch, eop_path, file_refs=file_refs)
    return orientation


def add_ground_observer(project, world, ground, mode, participants):
    """HART15M регистрирует скан у коррелятора. В режиме shared это также антенна приёма обоих КА."""
    # XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
    from planner.physics.antenna.antenna import az_el
    craft = world_input(project, 'body')
    sky = deepcopy(craft.snapshot.config["sources"])
    sid = "ground-a" if mode=="shared" else "HART15M"
    feed = "feed-ground-a" if mode=="shared" else "hart-feed"
    instrument = {"site_id":sid,"band":"GP2","sample_rate_hz":1000.,"bits_per_sample":2,"streams":1,"representation":"real",
        "capacity_bytes":1000000,"writer_bps":10000.,
        "correlation_channel":{"frequency_hz":40e9,"bandwidth_hz":400.,"polarization":"R","sefd_jy":150.}}
    # XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
    station = {**deepcopy(ground.snapshot.config["stations"][0]),"station_id":sid,"name":"HART15M",
        "ecef_m":[5085490.8006,2668161.4281,-2768692.6691], "max_az_speed_deg_s":2., "max_el_speed_deg_s":1.}
    az,el = az_el(sky[0],station,ground.snapshot.epoch_utc,0.,eop_values(ground.snapshot.config))
    station["initial_state"]={"az_deg":az-2.,"el_deg":el}
    if mode=="shared":
        observer = ground
        cfg = observer.snapshot.config
        cfg["stations"][0]=station
        cfg["sources"].extend(sky)
        cfg["system_instruments"][feed]["observation_contract"]["recorder"]=instrument
        for comp in world["components"]:
            if comp["id"]==sid:
                comp["title"]="HART15M"
    else:
        station.pop("receiver",None)
        observer=ExperimentIntent(name="hart-observatory",goals=Goals(name="ground-goals"),snapshot=ground.snapshot.clone())
        cfg=observer.snapshot.config
        cfg.update(stations=[station],sources=sky)
        cfg.pop("system_instruments",None)
        observer=attach_ground_instrument(observer,instrument_id=feed,title="Приёмник GP2 HART15M",carrier_id=sid,
            position_m=[0.,0.,0.],quaternion_wxyz=[1.,0.,0.,0.],
            observation_contract={"available":True,"unavailable":[],"exclusive_resources":["front-end"],"recorder":instrument})
        world["components"].extend([{"id":sid,"title":"HART15M","kind":"ground_antenna","roles":["carrier"]},
            {"id":feed,"title":"Приёмник GP2 HART15M","kind":"receiver","roles":["instrument"]}])
        world["mounts"].append({"carrier_id":sid,"instrument_id":feed,"position_m":[0.,0.,0.],"quaternion_wxyz":[1.,0.,0.,0.]})
        world["model_bindings"].extend([{"component_id":sid,"input_ref":observer.name,"object_id":"station:"+sid},
            {"component_id":feed,"input_ref":observer.name,"object_id":"instrument:"+feed}])
    observer.snapshot.config["minimum_stations_per_science_scan"]=1
    observer.snapshot.config["sample_axis_rates"]=True
    for key,source in zip(("target","science-target"),sky,strict=True):
        world["model_bindings"].append({"component_id":key,"input_ref":observer.name,"object_id":"source:"+source["source_id"]})
    for obs in world["observations"]:
        obs["instrument_ids"].append(feed)
    participants["HART15M"] = {"input_ref":observer.name,"station_id":sid,"instrument":feed,"band":"GP2",
                               "log_gain_std":.02,"phase_std_rad":.03,"clock_std_s":1e-13,"orbit_std_m":0.}
    if mode=="separate":
        project.add_item(observer)
    return {"HART15M":{"name":"HART15M","velocity_m_per_year":[-.0011,.0193,.0163],
        "coordinate_epoch_mjd":55197.,"axis_offset_m":1.495,"mount":"AZEL"}}


def make_variant(ephemeris_path=None, eop_path=None, *, file_refs=None, rounds=None, ground_mode='none'):
    """Добавить наземный телескоп или изменить число записей в существующей программе."""
    if ground_mode not in ('none', 'separate', 'shared'):
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'ground_mode должен быть none, separate или shared', field='ground_mode', example='S09')
    project = load_world_project(__file__)
    world = world_input(project).data
    config = world['joint_science']['config']
    delay = config['delay_model']
    if file_refs is not None:
        if ephemeris_path is not None:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите один комплект входов ARIADNA', field='file_refs', example='S09')
        delay['file_refs'] = file_refs
    elif ephemeris_path is not None:
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        delay.pop('file_refs', None)
        delay.update(ephemeris_path=str(Path(ephemeris_path).resolve(strict=True)),
                     eop_path=str(Path(eop_path).resolve(strict=True)))
        orientation = earth_orientation(world['epoch_utc'], eop_path, None)
        for model in project.get_items():
            if isinstance(model, ExperimentIntent):
                model.snapshot.config['eop'] = orientation.copy()
    if rounds is None and ground_mode == 'none':
        return project
    if rounds is None:
        rounds = len(world['observations'])
    if type(rounds) is not int or rounds < 2:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Нужны скан калибратора и хотя бы один скан научной цели', field='rounds', example='S09')
    set_session_horizon(project, world, (300. if ground_mode == 'shared' else 85.) * rounds)
    first, target = world['observations'][:2]
    del world['observations'][1:]
    del world['transfers'][2:]
    recording_cycles(world, rounds=rounds, first_deadline_s=world['horizon_s'], cycle_s=0.)
    for scan in world['observations'][1:]:
        scan['target_id'] = target['target_id']
        world['constraints'].append({'name': 'calibrate-before-'+scan['id'], 'kind':'hard',
            'expression':{'kind':'precedence','before':first['id'],'after':scan['id']}})
    config['observation_ids'] = [row['id'] for row in world['observations']]
    config['as_of_s'] = world['horizon_s']
    for component in ('body', 'second-body'):
        item = world_input(project, component)
        scene = item.snapshot
        cfg = scene.config
        cfg['system_transmitters']['radio']['mount']['axis_drive']['prepoint_s'] = 82. + 20. * (rounds - 1)
        if ground_mode == 'separate':
            from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
            routed = configure_delivery_routes(item, {'ground-a': {'receiver_id':'HART15M','latency_parameter':'latency'}})
            item.snapshot = routed.snapshot
        if ground_mode == 'shared':
            from planner.physics.spacecraft.orientation import virk_geometry_batch
            mount = cfg['system_transmitters']['radio']['mount']
            body = cfg['soap_payload']['spacecraft']
            view, = virk_geometry_batch([body['quaternion']], [np.array(body['state_vector'][:3])*1000.],
                [5085490.8006,2668161.4281,-2768692.6691], scene.epoch_utc, [0.], eop_values(cfg), mount)
            az, el = min(view['mount_solutions_deg'], key=lambda pair: abs(pair[0]))
            mount['axis_drive']['initial_deg'] = [az-1.5, el+.5]
    if ground_mode != 'none':
        delay['stations'] = add_ground_observer(project, world, world_input(project, 'ground-a'),
                                                ground_mode, config['participants'])
        if ground_mode == 'separate':
            config['receiver_id'] = 'HART15M'
        world['optimization'] = bandwidth_design(config['participants'])
    return project


def bandwidth_design(participants):
    """Одна переменная L1 настраивает все потоки на одинаковую полосу корреляции."""
    targets=[]
    for name,spec in participants.items():
        path=["snapshot","config","system_instruments",spec["instrument"],"observation_contract"]
        if "station_id" in spec:
            path+=["recorder","correlation_channel","bandwidth_hz"]
        else:
            path+=["instrument","recording_streams",0,"correlation_channel","bandwidth_hz"]
        targets.append({"input_ref":spec.get("input_ref",name),"path":path})
    return {"engine":"nsga","mode":"pareto","repair_limit":0,"parameters":{"generations":1,"population":4},
            "variables":[{"name":"correlation_bandwidth_hz","kind":"parameter","bounds":[200.,400.],"step":200.,"targets":targets}]}


def search_bandwidth(planner,project):
    """Сохранить результаты штатного L1, используя переменные и критерии данного мира."""
    return planner.run_task(world_input(project), task="optimize_experiment_system")


if __name__ == '__main__':
    sweep(__file__, change, score, x='bandwidth_hz', y='max_flux_std_jy', values=[200.0, 400.0])
