"""S09. Запись двух бортов, доставка на общую станцию, ARIADNA и совместная оценка потока.

Первый скан измеряет опорный источник. Затем оба КА поворачиваются и записывают
исследуемую цель. Все аппаратные параметры ниже являются явными учебными входами.
"""

from planner.errors import PlannerError
from planner.presets.tracking import (
    delivery_order, make_experiment, make_observing_system, make_pair_experiment, prepare_pointing,
    recording_cycles, shared_station_array,
)

# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
# Начало задано по UTC. Интервал расчёта, шаг интегрирования и период
# записи телеметрии указаны в секундах. Сетку планирования задаёт L2.
# Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
# Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
# Программа наблюдений ниже может явно заменить его наведением на цель.
# angular_velocity. rad/s в осях корпуса.
# inertia_tensor. Главные моменты, kg*m^2.
# mass. Масса аппарата в сборе, кг.
# Плоские поверхности в осях корпуса: центры в m относительно центра
# масс, единичные нормали, площади в m^2. Оптические коэффициенты
# reflectivity/specularity безразмерны и не являются КПД батареи.
# Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
# Это геометрия для сил/моментов излучения. Электрический баланс
# определяется отдельными, явно заданными параметрами resources.
# Одна запись parameters описывает пирамиду из четырёх маховиков.
# Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
# initial_speed. Четыре скорости, rad/s.
# speed_limit. rad/s; предел момента H=Izz*speed_limit.
# dump_speed. dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
# Ноль не означает выключение привода; задавайте параметры явно.
# control_order. Маховики; второй орган выключен.
# Команды stop/scan/slew/dump задаются программой опыта отдельно.
# Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
# секунды координации, эфемериды, гравитационные константы и магнитное поле.
# Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
# RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
# cryogenic_receiver_groups. Явная зависимость этих каналов от охлаждения.
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration
import argparse
from planner.program_source import project_program
from planner.client.project_inputs import apply_input_versions, run_program
import json
from pathlib import Path
import math
from copy import deepcopy
import numpy as np
from planner import MissionPlanner
from planner.domain import ExperimentIntent, Goals, MissionProject
from planner.physics.astrometry.geometry import eop_values
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument


INPUT_VERSIONS = {}


def earth_orientation(epoch, eop_path, file_refs):
    """Интерполировать C04 к эпохе; наземная геометрия и ARIADNA используют один файл."""
    from planner.presets.geodesy import c04_orientation
    orientation, _ = c04_orientation(epoch, eop_path, file_refs=file_refs)
    return orientation


def add_ground_observer(project, world, ground, mode, participants):
    """HART15M регистрирует скан у коррелятора. В режиме shared это также антенна приёма обоих КА."""
    # XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
    from planner.physics.antenna.antenna import az_el
    craft = project.get_item("transmitting-spacecraft")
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


def make_project(ephemeris_path=None, eop_path=None, *, file_refs=None, rounds=3, ground_mode="none"):
    """Задать физические и измерительные входы двух КА и конечный пункт корреляции."""
    # Сохранённые вызовы передавали добавочное время до первого срока доставки.
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    # Каждый новый контакт доставляет запись именно своего цикла.
    # Перед первым сеансом привод наземной антенны выходит из заданного стояночного положения.
    # В этом опыте для доставки нужна одна станция. Состав и нативная модель
    # описывают один и тот же комплект установленных приборов.
    # Отдельные наземные сканы в этой постановке не наблюдают VLBI-цель.
    # Станция ground-a обслуживает оба канала доставки.
    import ariadna_data
    if type(rounds) is not int or rounds < 2:
        raise PlannerError("EXAMPLE_ROUNDS_INVALID", "Нужны скан калибратора и хотя бы один скан научной цели")
    if eop_path is None:
        eop_path = ariadna_data.catalogue_directory()/"EOPC04_14_IAU2000_62-now.cat"
    if file_refs is not None:
        if ephemeris_path is not None:
            raise PlannerError("EXAMPLE_FILE_SOURCE", "Укажите один комплект входов ARIADNA")
        files = {"file_refs":file_refs}
    else:
        files = {"ephemeris_path":str(Path(ephemeris_path).resolve(strict=True)),
                 "eop_path":str(Path(eop_path).resolve(strict=True))}
    if ground_mode not in ("none","separate","shared"):
        raise PlannerError("EXAMPLE_GROUND_MODE", "ground_mode должен быть none, separate или shared")
    # Две независимые орбиты, одна станция и по одной записи от каждого борта.
    items, world = shared_station_array(horizon_s=82. + 20. * (rounds - 1), ground_scan=False)
    recording_cycles(world, rounds=rounds, first_deadline_s=77., cycle_s=20.)
    world["system_id"] = "space-space-interferometer"
    world["planning"]["max_grid_cells"] = 5000
    # Общий интервал сеанса и срок поступления задаются как условия опыта.
    # Переходы между полями и наведение на КА проверяются по кинематике.
    world["horizon_s"] = max(world["horizon_s"], (300. if ground_mode=="shared" else 85.) * rounds)
    world["planning"]["max_grid_cells"] = 20000
    world["components"].append({"id":"science-target","title":"Исследуемый точечный источник","kind":"sky_source","roles":["target"]})
    next(row for row in world["components"] if row["id"]=="target")["title"] = "Калибратор потока"
    for obs in world["observations"][1:]:
        obs["target_id"] = "science-target"
    for transfer in world["transfers"]:
        transfer["deadline_s"] = world["horizon_s"]
    eop = earth_orientation(world["epoch_utc"],eop_path,file_refs)
    project = MissionProject(name="space-space")
    participants = {}
    for item in items:
        scene = item.scenario
        scene.horizon_s = world["horizon_s"]
        scene.config["eop"] = deepcopy(eop)
        if item.name != "ground-network":
            cfg = scene.config
            cfg["resources"]["base_power_w"][-1]["end_s"] = scene.horizon_s
            cfg["soap_payload"]["simulation"]["interval"] = scene.horizon_s
            target = deepcopy(cfg["sources"][0])
            target["ra_rad"] += math.radians(.25)
            target["source_id"] = "point-source"
            cfg["sources"].append(target)
            world["model_bindings"].append({"component_id":"science-target","input_ref":item.name,"object_id":"source:point-source"})
            # У реального потока 1000 отсчётов/с. Коррелируем 400 Гц в полосе GP2.
            receiver = cfg["system_instruments"]["receiver"]["observation_contract"]["instrument"]
            receiver["recording_streams"][0]["correlation_channel"] = {"frequency_hz":40e9,
                "bandwidth_hz":400., "polarization":"R", "sefd_jy":100. if item.name=="second-spacecraft" else 120.}
            participants[item.name] = {"instrument":"receiver","band":"GP2","log_gain_std":.03,"phase_std_rad":.04,
                                       "clock_std_s":2e-13,"orbit_std_m":.0001}
            if ground_mode=="separate":
                from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
                item=configure_delivery_routes(item,{"ground-a":{"receiver_id":"HART15M","latency_parameter":"latency"}})
            if ground_mode=="shared":
                from planner.physics.spacecraft.orientation import virk_geometry_batch
                mount=cfg["system_transmitters"]["radio"]["mount"]
                body=cfg["soap_payload"]["spacecraft"]
                view,=virk_geometry_batch([body["quaternion"]],[np.array(body["state_vector"][:3])*1000.],
                    [5085490.8006,2668161.4281,-2768692.6691],scene.epoch_utc,[0.],eop_values(cfg),mount)
                az,el=min(view["mount_solutions_deg"],key=lambda pair:abs(pair[0]))
                mount["axis_drive"]["initial_deg"]=[az-1.5,el+.5]
        project.add_item(item)
    positions = add_ground_observer(project,world,project.get_item("ground-network"),ground_mode,participants) if ground_mode!="none" else {}
    first, *science_scans = world["observations"]
    world["constraints"] = delivery_order(world) + [
        {"name": "calibrate-before-"+scan["id"], "kind":"hard",
         "expression":{"kind":"precedence","before":first["id"],"after":scan["id"]}}
        for scan in science_scans]
    world["joint_science"] = {"observation":"array_visibility", "science":"array_point_flux", "config":{
        "data_location":"ground", "processing":{"correlation_latency_s":1.,"fit_latency_s":.5,
            "source":"Учебная постоянная задержка после получения обеих записей и после корреляции"}, "participants":participants, "observation_ids":[row["id"] for row in world["observations"]],
        "point_sources":{"target":{"role":"calibrator","flux_jy":50.},"science-target":{"role":"science","flux_jy":12.}},
        "efficiency":.9,"receiver_id":"HART15M" if ground_mode=="separate" else "ground-a","as_of_s":world["horizon_s"],
        "delay_model":{"engine":"ariadna","stations":positions,"orbit_frame":"GCRS","orbit_max_gap_s":2.,
                       "block_s":.2,"sample_s":.1,"degree":3,"tropo":False,**files}}}
    world["objectives"].append({"name":"precision","metric":"max_flux_std_jy","source":"science","direction":"min","unit":"Jy"})
    world["optimization"] = bandwidth_design(participants)
    project.add_item(system_product("space-space-array",world))
    return apply_input_versions(project,INPUT_VERSIONS)


PROJECT_CODE = project_program(
    'space-space-flux',
    inputs='space-space-array',
    region='correlate',
)


def run_experiment(planner, project):
    """Назначить общие времена, исполнить оба борта, совместно коррелировать и оценить поток."""
    world = project.get_item("space-space-array")
    # aps:region correlate v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    visibilities = planner.synthesize(execution, seed=42)
    # aps:node estimate
    flux = planner.infer(visibilities)
    # aps:end correlate
    return checked, execution, visibilities, flux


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


def search_bandwidth(planner,project):
    """Сохранить результаты штатного L1, используя переменные и критерии данного мира."""
    world_name = PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]
    return planner.run_task(project.get_item(world_name), task="optimize_experiment_system")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris",type=Path,required=True)
    parser.add_argument("--eop",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--search-dir",type=Path,help="Каталог вариантов L1 и checkpoint поиска")
    parser.add_argument("--ground",choices=("none","separate","shared"),default="none")
    args = parser.parse_args()
    project = make_project(args.ephemeris,args.eop,rounds=args.rounds,ground_mode=args.ground)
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
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE, file_arguments={"eop_path": "eop"})
