"""S09. Запись двух бортов, доставка на общую станцию, ARIADNA и совместная оценка потока.

Первый скан измеряет опорный источник. Затем оба КА поворачиваются и записывают
исследуемую цель. Все аппаратные параметры ниже являются явными учебными входами.
"""

import argparse
import json
from pathlib import Path

from planner import MissionPlanner
from planner.client.study import world_input
from planner.program_source import experiment
from planner.world_source import load_world_project

from copy import deepcopy
import numpy as np
from planner.domain import ExperimentIntent, Goals
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import eop_values
from planner.presets.tracking import recording_cycles, set_session_horizon
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument


def make_project(*args, **options):
    if args or options:
        return make_variant(*args, **options)
    return load_world_project(__file__, 'world.py')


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
    sky = deepcopy(craft.scenario.config["sources"])
    sid = "ground-a" if mode=="shared" else "HART15M"
    feed = "feed-ground-a" if mode=="shared" else "hart-feed"
    instrument = {"site_id":sid,"band":"GP2","sample_rate_hz":1000.,"bits_per_sample":2,"streams":1,"representation":"real",
        "capacity_bytes":1000000,"writer_bps":10000.,
        "correlation_channel":{"frequency_hz":40e9,"bandwidth_hz":400.,"polarization":"R","sefd_jy":150.}}
    # XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
    station = {**deepcopy(ground.scenario.config["stations"][0]),"station_id":sid,"name":"HART15M",
        "ecef_m":[5085490.8006,2668161.4281,-2768692.6691], "max_az_speed_deg_s":2., "max_el_speed_deg_s":1.}
    az,el = az_el(sky[0],station,ground.scenario.epoch_utc,0.,eop_values(ground.scenario.config))
    station["initial_state"]={"az_deg":az-2.,"el_deg":el}
    if mode=="shared":
        observer = ground
        cfg = observer.scenario.config
        cfg["stations"][0]=station
        cfg["sources"].extend(sky)
        cfg["system_instruments"][feed]["observation_contract"]["recorder"]=instrument
        for comp in world["components"]:
            if comp["id"]==sid:
                comp["title"]="HART15M"
    else:
        station.pop("receiver",None)
        observer=ExperimentIntent(name="hart-observatory",goals=Goals(name="ground-goals"),scenario=ground.scenario.clone())
        cfg=observer.scenario.config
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
    observer.scenario.config["minimum_stations_per_science_scan"]=1
    observer.scenario.config["sample_axis_rates"]=True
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
        raise PlannerError('EXAMPLE_GROUND_MODE', 'ground_mode должен быть none, separate или shared')
    project = make_project()
    world = world_input(project).data
    config = world['joint_science']['config']
    delay = config['delay_model']
    if file_refs is not None:
        if ephemeris_path is not None:
            raise PlannerError('EXAMPLE_FILE_SOURCE', 'Укажите один комплект входов ARIADNA')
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
                model.scenario.config['eop'] = orientation.copy()
    if rounds is None and ground_mode == 'none':
        return project
    if rounds is None:
        rounds = len(world['observations'])
    if type(rounds) is not int or rounds < 2:
        raise PlannerError('EXAMPLE_ROUNDS_INVALID', 'Нужны скан калибратора и хотя бы один скан научной цели')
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
        scene = item.scenario
        cfg = scene.config
        cfg['system_transmitters']['radio']['mount']['axis_drive']['prepoint_s'] = 82. + 20. * (rounds - 1)
        if ground_mode == 'separate':
            from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
            routed = configure_delivery_routes(item, {'ground-a': {'receiver_id':'HART15M','latency_parameter':'latency'}})
            item.scenario = routed.scenario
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
        path=["scenario","config","system_instruments",spec["instrument"],"observation_contract"]
        if "station_id" in spec:
            path+=["recorder","correlation_channel","bandwidth_hz"]
        else:
            path+=["instrument","recording_streams",0,"correlation_channel","bandwidth_hz"]
        targets.append({"input_ref":spec.get("input_ref",name),"path":path})
    return {"engine":"nsga","mode":"pareto","repair_limit":0,"parameters":{"generations":1,"population":4},
            "variables":[{"name":"correlation_bandwidth_hz","kind":"parameter","bounds":[200.,400.],"step":200.,"targets":targets}]}


@experiment('space-space-flux')
def run_experiment(planner, project):
    """Назначить общие времена, исполнить оба борта, совместно коррелировать и оценить поток."""
    world = project.get_item("space-space-array")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate


def search_bandwidth(planner,project):
    """Сохранить результаты штатного L1, используя переменные и критерии данного мира."""
    return planner.run_task(world_input(project), task="optimize_experiment_system")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris",type=Path,required=True)
    parser.add_argument("--eop",type=Path)
    parser.add_argument("--rounds",type=int,default=None)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--search-dir",type=Path,help="Каталог вариантов L1 и checkpoint поиска")
    parser.add_argument("--ground",choices=("none","separate","shared"),default="none")
    args = parser.parse_args()
    project = make_project(args.ephemeris, args.eop, rounds=args.rounds, ground_mode=args.ground)
    with MissionPlanner(project,run_directory=args.search_dir) as planner:
        plan,execution,measure,estimate = run_experiment(planner,project)
        print(plan.status,execution.success,len(measure.records),estimate.inference,estimate.metrics)
        if args.search_dir:
            front=search_bandwidth(planner,project)
            print("Варианты полосы и целевые показатели:",front.results["front"])
        if args.output:
            args.output.write_text(json.dumps({k:v.to_dict() for k,v in zip(
                ("plan","execution","measurements","estimate"),(plan,execution,measure,estimate))},ensure_ascii=False))


if __name__ == "__main__":
    main()
