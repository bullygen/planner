"""Короткий SOAP-сценарий с явно заданным учебным радиометром.

make_configuration создаёт только научные входы, make_intent — задачу аппарата.
Запуск файла сохраняет входной JSON. С ключом --stages он также выполняет
открытую программу через MissionPlanner, установленный SoapAdapter и SOAP runtime.
Поток и характеристики приёмника синтетические, не паспорт аппаратуры.
"""

import argparse
from datetime import date
import json
from pathlib import Path
from planner.plugins.parameters import ParameterRecord, ParameterRegistry
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def make_configuration(target_id, *, band="GP3", reference_target=None, spectrum=False):
    """Вернуть science.radiometer для указанной пары ID источника и диапазона.

    Поток постоянен: 5 Jy; SEFD 1000 Jy, полоса 1 MHz, одна поляризация.
    Все числа имеют синтетическое происхождение. Функция не запускает SOAP.
    """
    definitions = [
        ("sefd", "flux_density", "Jy", 1000.0),
        ("bandwidth", "frequency", "Hz", 1000000.0),
        ("polarizations", "count", "1", 1),
        ("efficiency", "dimensionless", "1", 1.0),
        ("flux", "flux_density", "Jy", 5.0),
    ]
    sources = [{"target_id": target_id, "band": band, "flux_parameter": "flux"}]
    if reference_target is not None:
        definitions.append(("reference_flux", "flux_density", "Jy", 2.0))
        sources.append({"target_id": reference_target, "band": band, "flux_parameter": "reference_flux"})
    slopes = {target_id: "source_slope"}
    if spectrum:
        definitions.extend([
            ("amplitude", "flux_density", "Jy", 40.),
            ("center", "frequency", "Hz", 100e9 + 62500.),
            ("sigma", "frequency", "Hz", 75000.),
            ("source_slope", "flux_density", "Jy", 2.),
        ])
        if reference_target is not None:
            slopes[reference_target] = "reference_slope"
            definitions.append(("reference_slope", "flux_density", "Jy", -1.))
    records = [
        ParameterRecord(
            parameter_id=key,
            label=key,
            quantity=quantity,
            unit=unit,
            value=value,
            parameter_bounds=None,
            source_kind="synthetic",
            calibration_status="not_calibrated",
            coverage=["tutorial-radiometer"],
            model_assumptions=["Учебная постоянная характеристика, не измерение аппаратуры"],
            source_url_or_ref="declared-radiometer-example",
            retrieval_date=date.today().isoformat(),
        )
        for key, quantity, unit, value in definitions
    ]
    registry = ParameterRegistry("tutorial-radiometer", "tutorial-radiometer", 1, records)
    configuration = {
        "schema_version": "single-dish-radiometry-1.0",
        "parameter_registry": registry.to_dict(),
        "receivers": {band: {key: key for key in ("sefd", "bandwidth", "polarizations", "efficiency")}},
        "sources": sources,
        "data_location": "acquired",
        "noise": {"type": "independent", "source_ref": "declared-independent-thermal-noise"},
        "rank_rtol": 1e-12,
        "measurement_assumptions": "unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point",
    }
    if spectrum:
        # Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
        response = []
        for center in range(1, 31):
            weights = [0.] * 32
            weights[center-1:center+2] = [.25, .5, .25]
            response.append(weights)
        configuration["measurement_assumptions"] = "unresolved_gaussian_line; linear_continuum; rectangular_channels; independent_thermal_noise"
        configuration["line_spectrum"] = {
            "band": band, "target_id": target_id, "frequency_frame": "receiver",
            "edges_hz": [100e9 - 500000 + i * 31250 for i in range(33)], "response": response,
            "amplitude_parameter": "amplitude", "center_parameter": "center", "sigma_parameter": "sigma",
            "slope_parameters": slopes,
            "fit": {"initial_center_hz": 100e9, "initial_sigma_hz": 120000.,
                    "sigma_bounds_hz": [20000., 350000.], "flux_scale_jy": 10.},
        }
    return configuration


def set_reference_pointing(scene, off):
    """Вариант программы с отдельным наведением для общего опорного измерения."""
    import math
    from planner.physics.spacecraft.orientation import attitude_for_target

    scene.horizon_s = 88.
    config = scene.config
    config["soap_payload"]["simulation"]["interval"] = scene.horizon_s
    config["resources"]["base_power_w"][0]["end_s"] = scene.horizon_s
    source = config["sources"][0]
    # Оба источника имеют заданные синтетические потоки. Разные направления
    # требуют проверки фактического манёвра SOAP между экспозициями.
    ra, dec = source["ra_rad"] + math.radians(.25), source["dec_rad"]
    reference = {**source, "source_id": "reference-direction", "ra_rad": ra}
    config["sources"].append(reference)
    off.target_id = reference["source_id"]
    direction = [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)]
    off.parameters["target_quaternion_wxyz"] = attitude_for_target(direction, [1., 0., 0.], [0., 0., 1.], 0.)
    return off.target_id


def make_intent(*, seed=42, on_off=False, spectrum=False):
    """Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.

    seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
    последующем вызове планирования или моделирования, а не этой фабрикой.
    """
    intent = build_spacecraft_input(seed=seed, exposure_s=4.0, scan_count=3 if on_off else 1)
    scene = intent.snapshot
    scene.profile.observation, scene.profile.science = ("radiometer_observation", "radiometer_gls")
    goals = list(intent.goals.get_items())
    for goal in goals:
        goal.parameters["bands"] = ["GP3"]
        goal.parameters["recording_streams"] = [
            {
                "band": "GP3",
                "representation": "real",
                "sample_rate_hz": 2000000.0,
                "bits_per_sample": 2,
                "streams": 1,
                "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            }
        ]
    reference = set_reference_pointing(scene, goals[-1]) if on_off else None
    instrument = make_configuration(goals[0].target_id, reference_target=reference, spectrum=spectrum)
    if on_off:
        instrument["on_off_pairs"] = [{"on_goal": goal.name, "off_goal": goals[-1].name, "band": "GP3"}
                                       for goal in goals[:-1]]
    scene.config["science"] = {"radiometer": instrument}
    scene.config["soap_timeout_s"] = 15.0
    scene.config["transition"]["max_native_evaluations"] = 12
    intent.provenance.update(
        purpose="radiometer_api_example",
        production_configuration=False,
        instrument_inputs=("receiver-frame line and linear continua, synthetic thermal noise" if spectrum else
                           "explicit synthetic constant flux, sensitivity, bandwidth and independence"),
    )
    return intent


def run_experiment(planner, project):
    """Связать отсчёт потока с выполненной экспозицией и оценкой его ошибки."""
    intent = project.get_item("spacecraft-demo")
    # aps:region radiometry v2
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements = planner.synthesize(execution, seed=42)
    # aps:node estimate
    estimate = planner.infer(measurements)
    # aps:end radiometry
    return checked, execution, measurements, estimate


def main():
    """Сохранить постановку и, по выбору, результаты её пяти операций."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stages", action="store_true", help="Выполнить L2–L4 и записать результаты рядом с входом")
    parser.add_argument("--on-off", action="store_true", help="Два измерения источника и одна общая опорная экспозиция")
    parser.add_argument("--spectrum", action="store_true", help="Оценить амплитуду, центр и ширину линии на линейном континууме")
    args = parser.parse_args()
    intent = make_intent(on_off=args.on_off, spectrum=args.spectrum)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.stages:
        from planner import MissionPlanner
        from planner.domain import MissionProject

        project = MissionProject(name="radiometer-example")
        project.add_item(intent)
        with MissionPlanner(project) as planner:
            values = run_experiment(planner, project)
            result = {key: value.to_dict() for key, value in
                      zip(("plan", "execution", "measurements", "estimate"), values, strict=True)}
        args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
