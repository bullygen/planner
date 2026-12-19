"""Построение других вариантов опыта по явным параметрам. Основной мир задан в world.py."""

from planner.presets.interferometry import interferometer_session

from planner import World

from planner.presets.antenna import build_antenna_input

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
from planner.presets.spacecraft import resource_inputs

from copy import deepcopy
from pathlib import Path
from planner.errors import PlannerError
from planner.physics.antenna.antenna import visibility
from planner.physics.astrometry.geometry import eop_values
import math


def build_interferometry_input(*, seed=42, scan_count=6, service_s=2.0):
    """Три наземные станции и бортовой GP3. Чувствительность, небо и точность калибровки учебные."""
    # Учебный калибратор смещён на 0,25° по прямому восхождению.
    return interferometer_session(
        band="GP3",
        sample_rate_hz=4e9,
        calibrator_offset_deg=.25,
        scan_duration_s=10.,
        service_s=service_s,
        scan_count=scan_count,
        seed=seed,
    )


def ground_inputs(ephemeris_path=None, eop_path=None, *, seed=42, file_refs=None):
    """Наземные координаты и параметры CFX заданы здесь, без другого примера.

    XYZ — m, скорость — m/year, смещение оси — m, эпоха координат — MJD.
    BADARY и KALYAZIN заданы по CFX внешней ARIADNA; HART15M — по ITRF2014
    и материалам IVS. Ссылки по каждому входу приведены в главе S01.
    """
    # Координаты станции. ITRF2014, эпоха 2010.0.
    # Межосевое смещение, м (геодезическая съёмка).
    if file_refs is not None:
        if ephemeris_path is not None or eop_path is not None:
            raise PlannerError("EXAMPLE_FILE_SOURCE", "Выберите пути файлов или закреплённые входы проекта")
        files = {"file_refs": deepcopy(file_refs)}
    else:
        ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
        if not ephemeris.is_file():
            raise PlannerError("EXAMPLE_EPHEMERIS_REQUIRED", "ephemeris_path должен указывать на файл JPL")
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / "EOPC04_14_IAU2000_62-now.cat"
        files = {"ephemeris_path": str(ephemeris), "eop_path": str(Path(eop_path).expanduser().resolve(strict=True))}
    ground = build_antenna_input(seed=seed, scan_count=1).scenario
    # Координаты ITRF2014 и межосевые смещения из геодезической съёмки сети.
    from planner.presets.geodesy import STATIONS as station_data
    parameters = {}
    for station, (name, xyz, velocity, axis, epoch, mount) in zip(
        ground.config["stations"], station_data, strict=True
    ):
        station["ecef_m"] = xyz
        station["station_id"] = name
        if name == "HART15M":
            # IVS 2014, HartRAO, табл. 1. Ускорения, начальное положение, settle — входы опыта.
            station.update(max_az_speed_deg_s=2.,max_el_speed_deg_s=1.,
                           az_acceleration_deg_s2=.6,el_acceleration_deg_s2=.4,settle_s=2.)
        parameters[station["station_id"]] = {
            "name": name,
            "velocity_m_per_year": velocity,
            "coordinate_epoch_mjd": epoch,
            "axis_offset_m": axis,
            "mount": mount,
        }
    return (
        ground,
        {"engine": "ariadna", **files, "stations": parameters},
    )


def science_settings(source_id):
    """Вернуть малую статическую модель: один Jy в центре, GP3, два узла каждой квадратуры."""
    return {
        "bands": {
            "GP3": {
                "frequency_hz": 100000000000.0,
                "bandwidth_hz": 1000000000.0,
                "coherence_time_s": 5.0,
                "correlator_efficiency": 0.9,
            }
        },
        "spacecraft_sefd_jy": {"GP3": 1000.0},
        "calibration_covariance_jy2": None,
        "time_quadrature_order": 2,
        "frequency_quadrature_order": 2,
        "sky_model": {
            "source_id": source_id,
            "image_jy_per_pixel": [[0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]],
            "pixel_direction_cosine": 1e-08,
            "max_dense_pixels": 9,
            "reference_frequency_hz": 100000000000.0,
            "spectral_index": 0.0,
        },
        "reconstruction": {"ridge_precision_jy_minus2": 0.0, "tolerance": 1e-10, "max_iterations": 200},
        "dense_budget": {
            "max_visibilities": 64,
            "max_operator_elements": 4096,
            "max_covariance_elements": 16384,
        },
        "geometry": {
            "source_id": source_id,
            "sample_interval_s": 5.0,
            "max_samples": 64,
            "beam_weighting": "equal_samples",
            "beam_grid": {"shape": [3, 3], "pixel_direction_cosine": 1e-08, "max_pixels": 9},
        },
    }


def make_intent(ephemeris_path=None, eop_path=None, *, seed=42, scan_count=4, gap_s=0, station_count=1, file_refs=None):
    """Вернуть совместную программу сканов и поворотов с запасом орбиты для ARIADNA.

    ephemeris_path — местный файл JPL; eop_path — местный C04 рядом с каталогами.
    Если EOP не передан, используется комплект ariadna_data. Выбирается первая
    из явно заданных станций, видящая учебную цель на всём интервале скана.
    """
    if type(gap_s) is not int or gap_s < 0 or type(station_count) is not int or station_count < 1:
        raise PlannerError("EXAMPLE_STATION_GRID", "Задайте целый неотрицательный промежуток и положительное число станций")
    ground, delay = ground_inputs(ephemeris_path, eop_path, seed=seed, file_refs=file_refs)
    intent = build_interferometry_input(seed=seed, scan_count=scan_count)
    scene, config = intent.scenario, intent.scenario.config
    # Состав групп задаёт порядок сканов. Время подготовки направления
    # зависит от состояния аппарата и привода станции на выбранном префиксе.
    config["transition"]["idle_hold_parameters"] = {"additional_power_w":0.}
    scene.horizon_s = 600. + max(0, scan_count-4)*100.
    if gap_s:
        for rule in config["constraints"]:
            expr = rule["expression"]
            if expr["after"].startswith("service-for-"):
                expr["min_gap_s"] = float(gap_s)
    config["soap_payload"]["simulation"]["interval"] = scene.horizon_s
    config["soap_timeout_s"] = 15.0
    config["transition"]["max_native_evaluations"] = 40
    config["resources"] = resource_inputs(scene.horizon_s)
    source = config["sources"][0]
    candidates = []
    for template, station in zip(config["stations"], ground.config["stations"], strict=True):
        candidate = deepcopy(template)
        candidate.update(deepcopy(station))
        candidate.update(drive_mount="AZEL",
            station_id=station["station_id"], ecef_m=station["ecef_m"], availability=[[0.0, scene.horizon_s]]
        )
        candidate["provenance"] = {
            "synthetic": True,
            "coordinates": ("ITRF2014 at 2010.0, table 2.3" if station["station_id"]=="HART15M" else "upstream ARIADNA CFX example"),
            "drive_rates": ("IVS HartRAO 2014, table 1" if station["station_id"]=="HART15M" else "synthetic"),
            "acceleration_and_settle": "synthetic",
            "sefd": "explicit synthetic sensitivity",
            "availability": "declared tutorial interval",
        }
        # Достаточно одного видимого интервала для экспозиции; выбор времени остаётся у GDS.
        step = scene.time_quantum_s
        exposure = next(g.duration_s for g in intent.goals.get_items() if g.kind == "science_scan")
        if any(visibility(source, candidate, scene.epoch_utc, slot*step, slot*step+exposure,
                          eop_values(config), step_s=exposure, retain_samples=False)["visible"]
               for slot in range(math.floor((scene.horizon_s-exposure)/step)+1)):
            candidates.append(candidate)
    if not candidates:
        raise PlannerError("DEMO_GEOMETRY_UNAVAILABLE", "Ни одна заданная станция не видит учебный скан")
    config["stations"] = candidates[:station_count]
    config["ground_drive"] = {"engine":"antenna", "profile":"continuous-tracking-v3"}
    for goal in intent.goals.get_items():
        if goal.kind in ("science_scan","calibration_scan"):
            goal.parameters["ground_station_ids"] = [station["station_id"] for station in config["stations"]]
            goal.resources.extend("station:"+sid for sid in goal.parameters["ground_station_ids"])
    config["svlbi_receivers"] = {"space-GP3": {"carrier": "spacecraft", "band": "GP3"}}
    for station in config["stations"]:
        sid = station["station_id"]
        station["name"] = delay["stations"][sid]["name"]
        config["svlbi_receivers"][sid+"-GP3"] = {"carrier":"station:"+sid, "band":"GP3"}
    config["array_id"] = "tutorial-space-ground-baseline"
    delay["stations"] = {s["station_id"]: delay["stations"][s["station_id"]] for s in config["stations"]}
    delay.update(orbit_frame="GCRS", orbit_max_gap_s=1.0, block_s=6.0, sample_s=1.0, degree=3)
    config["science"] = science_settings(source["source_id"]) | {"delay_model": delay}
    scene.profile.observation, scene.profile.science = ("visibility", "image")
    intent.provenance.update(
        purpose="full_soap_ariadna_visibility_api_example",
        production_configuration=False,
        scientific_acceptance=False,
        calibration="linked offset calibration after each triplet; synthetic post-calibration covariance",
    )
    return intent


def make_world(intent):
    """Связать приёмники на спутнике и станциях с общей программой сканов."""
    config = intent.scenario.config
    world = World("space-ground-array", title="Интерферометр космос–Земля", model=intent)
    telescope = world.spacecraft(title="Орбитальный телескоп")
    carriers = {"spacecraft": telescope}
    for station in config["stations"]:
        sid = station["station_id"]
        carriers["station:" + sid] = world.station(sid, name="station:" + sid)
    receivers = []
    for name, receiver in config["svlbi_receivers"].items():
        carrier = carriers[receiver["carrier"]]
        location = "борт" if carrier == telescope else carrier.native
        title = "Приёмник " + receiver["band"] + ", " + location
        receivers.append(world.mount(name, on=carrier, title=title))
    targets = {s["source_id"]: world.source(s["source_id"], title=s["source_id"]) for s in config["sources"]}
    for goal in intent.goals.get_items():
        if goal.kind in {"science_scan", "calibration_scan"}:
            world.observe(targets[goal.target_id], with_instrument=receivers, exposure=goal.duration_s, name=goal.name)
    return world.build()


def search_bandwidth(planner, intent):
    """L1 варьирует обрабатываемую полосу GP3 при фиксированных источнике и скорости записи."""
    search = intent.clone()
    search.scenario.config["objectives"] = [
        {"name": "image_error", "source": "science", "metric": "image_nrmse", "direction": "min", "unit": "1"}
    ]
    return planner.optimize(search, variables=[{"name": "correlator_bandwidth", "kind": "config",
        "path": ["science", "bands", "GP3", "bandwidth_hz"], "bounds": [500000000., 1000000000.]}],
        generations=1, population=4)


def make_variant(*, intent=None, **options):
    from planner.domain import MissionProject
    if intent is None:
        intent = make_intent(**options)
    project = MissionProject(name="experiment")
    project.add_item(intent)
    project.add_item(make_world(intent))
    return project
