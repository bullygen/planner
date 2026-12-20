"""Увеличить полосу корреляции при той же орбите и программе сканов."""
from planner.client.study import sweep, world_input
from copy import deepcopy
from pathlib import Path
from planner.world_source import load_world_project
import math
from planner import World
from planner.errors import PlannerError
from planner.physics.antenna.antenna import visibility
from planner.physics.astrometry.geometry import eop_values
from planner.plugins.scheduler.spacecraft.calibrated_scans import observation_sequence
from planner.presets.antenna import build_antenna_input


def change(project, value):
    model = world_input(project, 'spacecraft')
    model.scenario.config['science']['bands']['GP3']['bandwidth_hz'] = value


def score(result):
    _, _, measurements, image = result
    return dict(image_nrmse=image.metrics['image_nrmse'], ssim=image.metrics['image_ssim'],
                observations=len(measurements.records))


def make_variant(ephemeris_path=None, eop_path=None, *, seed=None, scan_count=None, gap_s=0,
                 station_count=None, file_refs=None):
    project = load_world_project(__file__)
    if type(gap_s) is not int or gap_s < 0 or (station_count is not None and
            (type(station_count) is not int or station_count < 1)):
        raise PlannerError("EXAMPLE_ARGUMENTS_INVALID", "Задайте целый неотрицательный промежуток и положительное число станций", field='gap_s, station_count', scenario='S01')
    intent = world_input(project, 'spacecraft')
    scene = intent.scenario
    config = scene.config
    delay = config['science']['delay_model']
    if seed is not None:
        intent.seed = scene.seed = seed
    if ephemeris_path is not None:
        if file_refs is not None:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Выберите пути или ссылки на таблицы', field='file_refs', scenario='S01')
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        delay.pop('file_refs', None)
        delay.update(ephemeris_path=str(Path(ephemeris_path).expanduser().resolve(strict=True)),
                     eop_path=str(Path(eop_path).expanduser().resolve(strict=True)))
    elif file_refs is not None:
        delay['file_refs'] = file_refs
    if scan_count is not None:
        science = intent.goals.get('svlbi-batch:science-0')
        calibrator = intent.goals.get('svlbi-batch:calibration-0')
        service = intent.goals.get(science.parameters['service_goal_id'])
        parameters = science.parameters.copy()
        parameters.pop('calibration_goal_id', None)
        intent.goals, config['constraints'] = observation_sequence(
            science.target_id, calibrator.target_id, scan_count=scan_count,
            scan_duration_s=science.duration_s, calibration_duration_s=calibrator.duration_s,
            bands=parameters['bands'], service_s=service.duration_s, routine_parameters=parameters,
            calibration_parameters=calibrator.parameters,
            service_parameters={'additional_power_w': service.parameters['additional_power_w']})
        scene.horizon_s += max(0, scan_count - 4) * 100.
        config['soap_payload']['simulation']['interval'] = scene.horizon_s
        config['resources']['base_power_w'][-1]['end_s'] = scene.horizon_s
        for station in config['stations']:
            station['availability'][-1][1] = scene.horizon_s
    if gap_s:
        for rule in config['constraints']:
            expr = rule['expression']
            if expr.get('after', '').startswith('service-for-'):
                expr['min_gap_s'] = float(gap_s)
    if station_count is not None:
        select_stations(intent, station_count)
    if scan_count is not None or station_count is not None:
        stations = [station['station_id'] for station in config['stations']]
        for goal in intent.goals.get_items():
            if goal.kind in ('science_scan', 'calibration_scan'):
                goal.parameters['ground_station_ids'] = stations
                goal.resources = ['spacecraft', *('station:' + sid for sid in stations)]
        original = world_input(project)
        changed = make_world(intent).data
        original.data.update({key: changed[key] for key in ('components', 'model_bindings', 'mounts', 'observations', 'horizon_s')})
    return project


def select_stations(intent, count):
    """Добавить видимые станции из геодезического каталога на интервале текущей программы."""
    from planner.presets.geodesy import STATIONS
    scene = intent.scenario
    config = scene.config
    stations = config['stations']
    source = config['sources'][0]
    step = scene.time_quantum_s
    exposure = next(g.duration_s for g in intent.goals.get_items() if g.kind == 'science_scan')
    delay = config['science']['delay_model']
    network = build_antenna_input(scan_count=1).scenario.config['stations']
    for template, (sid, xyz, velocity, axis, epoch, mount) in zip(network, STATIONS, strict=True):
        if len(stations) >= count:
            break
        if sid in delay['stations']:
            continue
        candidate = {**deepcopy(stations[0]), **template, 'name': sid, 'station_id': sid, 'ecef_m': xyz}
        if not any(visibility(source, candidate, scene.epoch_utc, t*step, t*step+exposure,
                              eop_values(config), step_s=exposure, retain_samples=False)['visible']
                   for t in range(math.floor((scene.horizon_s-exposure)/step)+1)):
            continue
        candidate['provenance'].update(coordinates='upstream ARIADNA CFX example', drive_rates='synthetic')
        stations.append(candidate)
        delay['stations'][sid] = dict(name=sid, velocity_m_per_year=velocity, coordinate_epoch_mjd=epoch,
                                      axis_offset_m=axis, mount=mount)
        config['svlbi_receivers'][sid+'-GP3'] = {'carrier':'station:'+sid, 'band':'GP3'}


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
    for name, receiver in sorted(config["svlbi_receivers"].items(), key=lambda pair: pair[1]['carrier'] != 'spacecraft'):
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
        parameters={'generations': 1, 'population': 4})


REPORT_SCHEMA = {
    "type": "object",
    "required": ["feasible", "executed_scans", "science_metrics", "metric_units"],
    "properties": {
        "feasible": {"type": "boolean"},
        "executed_scans": {"type": ["integer", "null"], "minimum": 0},
        "science_metrics": {"type": ["object", "null"]},
        "metric_units": {"type": "object"},
    },
    "additionalProperties": False,
}


def make_report(planner, evaluation, *, name="my-interferometry-report"):
    """Схема передачи принадлежит этому опыту; измените её под свой анализ.

    Здесь выбраны число исполненных сканов и метрики научной модели.
    Батарея, накопители, два радиоканала и особый science_score не обязательны.
    Неизвестная наука остаётся None, единицы берутся из ответа L4.
    """
    from planner.domain import DataProduct

    report = DataProduct(
        name=name,
        format_id="my-interferometry-report-1.0",
        data_schema=REPORT_SCHEMA,
        data={
            "feasible": evaluation.feasible,
            "executed_scans": (
                sum(a.kind == "science_scan" for a in evaluation.twin.executed_actions)
                if evaluation.twin
                else None
            ),
            "science_metrics": deepcopy(evaluation.science.metrics) if evaluation.science else None,
            "metric_units": deepcopy(evaluation.science.metric_units) if evaluation.science else {},
        },
        provenance={"evaluation_ref": evaluation.name, "evaluation_fingerprint": evaluation.fingerprint()},
    )
    return planner.configure(planner.project, entity=report.to_dict())


if __name__ == '__main__':
    sweep(__file__, change, score, x='bandwidth_hz', y='image_nrmse', values=[500000000.0, 1000000000.0])
