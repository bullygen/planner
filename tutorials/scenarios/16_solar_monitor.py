"""S04. Два бортовых радиометра наблюдают диск Солнца и доставляют измерения общей станции.

Скалярный сигнал в принятой полосе задан синтетической кривой. Корпуса проверяются
SOAP по собственным ограничениям и оба боковых прибора — по ориентации их креплений.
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
from planner.authoring import point_receiver
from planner.domain import MissionProject
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.parameters import ParameterRegistry


INPUT_VERSIONS = {}


def solar_response(horizon, band, noise):
    """Спектрально интегрированная облучённость в W/m²; световая кривая и каталог заданы отдельно."""
    definitions = [
        ("threshold","irradiance","W/m2",5e-11), ("minimum_exposure","time","s",1.),
        ("merge_gap","time","s",1.), ("minimum_match_overlap","time","s",.25),
        ("processing_delay","time","s",2.), ("quiet","irradiance","W/m2",1e-11),
        ("bright","irradiance","W/m2",8e-11), ("weak","irradiance","W/m2",3e-11),
        ("sigma","irradiance","W/m2",noise), ("reference","time","s",1.)]
    parameters = ParameterRegistry.synthetic("solar-scalar", definitions,
        assumptions="Учебная радиометрия в полосе GP2, шум белый",
        source="declared_in_tutorial", date="2026-11-22")
    context = {"schema_version":"solar-event-observations-1.0","instrument_id":"receiver","event_class":"flare",
        "start_s":0.,"end_s":horizon,"measurement_unit":"W/m2",
        "parameter_registry":parameters.to_dict(),
        "response":{"status":"model_known",**{k+"_parameter":k for k,_,_,_ in definitions[:5]}},
        "observation_history_complete":True,"event_catalog_complete":True,
        "freshness":{"receiver_id":"ground-a","initial_generated_at_s":None},
        "events":[{"event_id":k,"event_class":"flare","start_s":a,"end_s":b,"source_ref":"synthetic-event-catalogue"}
                  for k,a,b in [("peak-a",64.,72.),("low-flux",84.,92.),("between-scans",94.,98.),("peak-b",104.,112.)] if b<=horizon]}
    segments,previous=[],0.
    for begin,end,value in [(64.,72.,"bright"),(84.,92.,"weak"),(94.,98.,"bright"),(104.,112.,"bright"),(124.,132.,"bright")]:
        if begin>=horizon:
            break
        segments.append({"start_s":previous,"end_s":begin,"value_parameter":"quiet"})
        previous=min(end,horizon)
        segments.append({"start_s":begin,"end_s":previous,"value_parameter":value})
    if previous<horizon:
        segments.append({"start_s":previous,"end_s":horizon,"value_parameter":"quiet"})
    return {"observation":"solar_observation","science":"solar_events","parameters":{},"science_config":{"solar":{
        "schema_version":"solar-observer-1.0","context":context,"source_model":{
            "kind":"piecewise_constant_white_gaussian","target_id":"solar-disk","band":band,"receiver_id":"ground-a",
            "signal_segments":segments,"noise_sigma_parameter":"sigma","noise_reference_exposure_parameter":"reference",
            "source_ref":"synthetic-radio-irradiance","assumptions":"Полный незакрытый диск в поле зрения, учебная кривая и белый шум",
            "disk_geometry":{"instrument_id":"receiver","half_field_rad":math.radians(1.)}}}}}


def make_project(*, rounds=5):
    """Задать поле зрения двух радиометров и сроки доставки измерений."""
    # Сохранённые вызовы передавали добавочное время до первого срока доставки.
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    # Каждый новый контакт доставляет запись именно своего цикла.
    # Перед первым сеансом привод наземной антенны выходит из заданного стояночного положения.
    from astropy.coordinates import get_body_barycentric
    from scipy.spatial.transform import Rotation
    from planner.physics.spacecraft.orientation import attitude_for_target
    from planner.physics.astrometry.geometry import times
    if type(rounds) is not int or rounds<2:
        raise PlannerError("EXAMPLE_ROUNDS_INVALID", "Программе необходимы хотя бы два цикла")
    # Один приёмный пункт обслуживает установленные на разных бортах радиометры.
    models, system = shared_station_array(horizon_s=82. + 20. * (rounds - 1), ground_scan=False)
    first, second, ground = models
    craft = [first, second]
    project=MissionProject(name="solar-monitoring")
    instant=times(craft[0].scenario.epoch_utc,0.,0.)
    sun=(get_body_barycentric("sun",instant,ephemeris="builtin")-get_body_barycentric("earth",instant,ephemeris="builtin")).xyz.to_value("m")
    observer=np.mean([np.array(c.scenario.config["soap_payload"]["spacecraft"]["state_vector"][:3])*1000. for c in craft],axis=0)
    ray=sun-observer
    ray/=np.linalg.norm(ray)
    source={"source_id":"solar-disk","name":"Диск Солнца","frame":"ICRF","ra_rad":math.atan2(ray[1],ray[0])%(2*math.pi),
            "dec_rad":math.asin(ray[2]),"mode":"point","priority":1.,"scientific_value":1.,"urgency":0.,
            "provenance":{"ephemeris":"astropy_builtin","direction_epoch":craft[0].scenario.epoch_utc}}
    # Крепление связывает локальные X/Z радиометра с корпусом. Корпус сохраняет собственную безопасную ориентацию.
    sensor_sky=Rotation.from_quat(attitude_for_target(ray,[1.,0.,0.],[0.,0.,1.],0.),scalar_first=True)
    for i,item in enumerate(craft):
        cfg=item.scenario.config
        pointing=cfg["sources"][0]
        ra,dec=pointing["ra_rad"],pointing["dec_rad"]
        body_direction=[math.cos(dec)*math.cos(ra),math.cos(dec)*math.sin(ra),math.sin(dec)]
        body=Rotation.from_quat(attitude_for_target(body_direction,[1.,0.,0.],[0.,0.,1.],0.),scalar_first=True)
        mount=(body.inv()*sensor_sky).as_quat(scalar_first=True).tolist()
        title = "Солнечный радиометр, " + ("КА-1" if i == 0 else "КА-2")
        response = solar_response(system["horizon_s"], "GP2", 1e-12 if i == 0 else 3e-12)
        point_receiver(system, item, "receiver", title=title, quaternion_wxyz=mount, measurement=response)
        cfg["sources"] = [deepcopy(source)]
        next(r for r in system["model_bindings"] if r["component_id"]=="target" and r["input_ref"]==item.name)["object_id"]="source:solar-disk"
        project.add_item(item)
    next(c for c in system["components"] if c["id"]=="target")["title"]="Диск Солнца, полоса GP2"
    project.add_item(ground)
    system["system_id"]="solar-monitors"
    system["planning"].update(max_grid_cells=10000,max_checks=8)
    system["observations"],system["transfers"]=[],[]
    for n in range(rounds):
        deadline_s = 82. + 20.*n
        for feed,line in [("receiver","downlink"),("second-receiver","second-link")]:
            obs=f"{feed}-scan-{n+1}"
            system["observations"].append({"id":obs,"target_id":"target","instrument_ids":[feed],
                "duration_s":2.})
            system["transfers"].append({"id":"send-"+obs,"connection_id":line,"instrument_ids":[feed],"observation_ids":[obs],
                "duration_s":2.,"deadline_s":deadline_s})
    system["constraints"] = delivery_order(system)
    project.add_item(system_product("solar-world",system))
    return apply_input_versions(project,INPUT_VERSIONS)


PROJECT_CODE = project_program(
    'solar-monitoring',
    inputs='solar-world',
    region='monitor',
)


def run_experiment(planner,project):
    """Общий GDS и SOAP; у каждого солнечного прибора собственные измерения и результат обнаружения."""
    world=project.get_item("solar-world")
    # aps:region monitor v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule=planner.schedule(intent)
    # aps:node check
    checked=planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements=planner.run_task(execution,task="synthesize_instrument",instrument_id="receiver",input_ref="transmitting-spacecraft",seed=42)
    # aps:node estimate
    events=planner.infer(measurements)
    # aps:node auxiliary
    auxiliary=planner.run_task(execution,task="synthesize_instrument",instrument_id="receiver",input_ref="second-spacecraft",seed=43)
    # aps:node auxiliary_events
    auxiliary_events=planner.infer(auxiliary)
    # aps:end monitor
    return checked,execution,measurements,events,auxiliary,auxiliary_events


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds",type=int,default=5)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    project=make_project(rounds=args.rounds)
    with MissionPlanner(project) as planner:
        values=run_experiment(planner,project)
    for dataset,result in (values[2:4], values[4:6]):
        print(dataset.provenance["instrument_measurement"]["input_ref"],len(dataset.records),result.metrics)
    if args.output:
        args.output.write_text(json.dumps({k:v.to_dict() for k,v in zip(
            ("plan","execution","measurements","estimate","auxiliary","auxiliary_events"),values,strict=True)},ensure_ascii=False))


if __name__ == "__main__":
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE)
