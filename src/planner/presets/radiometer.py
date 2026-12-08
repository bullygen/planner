"""GP3 teaching receiver, synthetic line calibration, recording and wheel-unload sequence."""
from dataclasses import dataclass
from copy import deepcopy

from astropy import units as u

from planner.plugins.parameters import ParameterRegistry
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument


@dataclass
class Radiometer:
    """Teaching radiometer with a 1 MHz band, one polarization and a 32-channel line response.

    The default line has an amplitude of 40 Jy and a width of 75 kHz.
    Calibration, signal and noise assumptions are available in the returned model.
    """

    title: str
    sefd: u.Quantity
    band: str = 'GP3'

    def measurement(self, target, *, reference_target=None, spectrum=False):
        """Create an independent model of the selected target and reference beam."""
        sefd = float(self.sefd.to_value(u.Jy, equivalencies=None)) if isinstance(self.sefd, u.Quantity) else self.sefd
        return _measurement(target, band=self.band, sefd_jy=sefd, reference_target=reference_target, spectrum=spectrum)

    def spectrum(self, model, *, on, reference):
        """Associate each science exposure with its actual reference exposure."""
        from planner.plugins.science.spacecraft.radiometer_model import assign_reference
        assign_reference(model, band=self.band, on=on, reference=reference)

    def mount(self, intent, *, measurement, position_m, quaternion_wxyz):
        """Install the receiver and its science model at the given pose for all science exposures."""
        intent = intent.clone()
        scene = intent.scenario
        scene.profile.observation, scene.profile.science = 'radiometer_observation', 'radiometer_gls'
        scene.config['science'] = {'radiometer': measurement}
        scene.config['soap_timeout_s'] = 15.
        scene.config['transition']['max_native_evaluations'] = 12
        intent.provenance.update(
            purpose='radiometer_api_example', production_configuration=False,
            instrument_inputs=('receiver-frame line and linear continua, synthetic thermal noise' if 'line_spectrum' in measurement
                               else 'explicit synthetic constant flux, sensitivity, bandwidth and independence'))
        goals = list(intent.goals.get_items())
        recording = {'band': self.band, 'representation': 'real', 'sample_rate_hz': 2000000.,
                     'bits_per_sample': 2, 'streams': 1, 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}
        for goal in goals:
            goal.parameters['bands'] = [self.band]
            goal.parameters['recording_streams'] = [deepcopy(recording)]
        for target in intent.scenario.config['sources']:
            target.update(mode='point', priority=1., scientific_value=1., urgency=0.)
        contract = {'roll_rad': 0., 'pointing_tolerance_rad': goals[0].parameters['pointing_tolerance_rad'],
                    'partial_science_allowed': False, 'instrument': {
                        'name': self.band, 'provenance': {'source': 'tutorial'}, 'exclusive_resources': ['radiometer'],
                        'additional_power_w': goals[0].parameters.get('additional_power_w', 0.),
                        'bands': [self.band], 'recording_streams': [recording]}}
        return attach_observing_instrument(intent, instrument_id='radiometer', title=self.title, position_m=position_m,
                                           quaternion_wxyz=quaternion_wxyz, observation_contract=contract)


def _measurement(target_id, *, band, sefd_jy, reference_target, spectrum):
    """Вернуть science.radiometer для указанной пары ID источника и диапазона.

    Поток постоянен: 5 Jy; SEFD 1000 Jy, полоса 1 MHz, одна поляризация.
    Все числа имеют синтетическое происхождение. Функция не запускает SOAP.
    """
    definitions = [
        ("sefd", "flux_density", "Jy", sefd_jy),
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
    registry = ParameterRegistry.synthetic("tutorial-radiometer", definitions,
        assumptions="Учебная постоянная характеристика, не измерение аппаратуры",
        source="declared-radiometer-example", date="2026-11-22")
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


def start_at_reference(intent, reference, *, before=()):
    """Set the initial pointing and optionally require the reference before the listed exposures."""
    config = intent.scenario.config
    config['soap_payload']['spacecraft']['quaternion'] = reference.parameters['target_quaternion_wxyz']
    config['transition']['idle_hold_parameters'] = {'additional_power_w': 0.}
    for on in before:
        config['constraints'].append({'name': 'reference-before-' + on.name, 'kind': 'hard',
            'expression': {'kind': 'precedence', 'before': reference.name, 'after': on.name}})


def add_wheel_unloads(intent):
    """Две разгрузки с измерением изменения импульса и обязательной стабилизацией."""
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize

    scene = intent.scenario
    config = scene.config
    payload = config["soap_payload"]
    # После первой разгрузки давление света и гравитационный момент
    # продолжают менять момент маховиков между наблюдениями.
    # Начальное состояние из soap_configuration — покой. Измеряем накопление
    # при разгоне, торможении и удержании под внешними моментами в самом опыте.
    engines = []
    for axis in range(3):
        for lever in (-1., 1.):
            for sign in (-1., 1.):
                position, velocity = [0.]*3, [0.]*3
                position[(axis+2) % 3] = lever
                velocity[(axis+1) % 3] = 2000.*sign
                engines.append({"position": position, "effective_exhaust_velocity_body_m_s": velocity,
                                "propellant_mass_kg": 2., "max_thrust_n": 2.})
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"].update(initial_propellant_kg=24., propellant_reserve_kg=1.)
    # Снять общий OFF первым, затем один раз навестись на источник.
    # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
    points = list(intent.goals.get_items())
    science_pointing = points[0].parameters["target_quaternion_wxyz"]
    ons = [goal for goal in points if goal.target_id == points[0].target_id]
    refs = [goal for goal in points if goal.target_id != points[0].target_id]
    config["transition"]["max_native_evaluations"] = 36
    scene.horizon_s = 474.
    payload["simulation"].update(interval=scene.horizon_s, step=.25, output_step=1.)
    config["resources"]["base_power_w"][0]["end_s"] = scene.horizon_s
    for index in (1, 2):
        support, constraints = dump_and_stabilize(name=f"unload-{index}",
            dump_duration_s=20.,
            stabilization_duration_s=100., policy={"offset_s":70., "slope_s_per_mm_s":14.},
            delta_v_measure="total", target_quaternion_wxyz=science_pointing,
            pointing_tolerance_rad=ons[0].parameters["pointing_tolerance_rad"], wheel_residual_limits_nms=[1e-6]*4,
            angular_rate_limit_rad_s=1e-7, dump_power_w=0., stabilization_power_w=0.)
        for goal in support.get_items():
            intent.goals.add(goal)
        config["constraints"].extend(constraints)
    # Очерёдность нужна для измерения влияния разгрузки между двумя ON.
    sequence = [ref.name for ref in refs]
    sequence.extend([ons[0].name, "unload-1:dump", "unload-1:stabilize"])
    sequence.extend(goal.name for goal in ons[1:])
    sequence.append("unload-2:dump")
    for before, after in zip(sequence, sequence[1:]):
        if before == "unload-1:dump":
            continue  # Смежность уже задана dump_and_stabilize.
        config["constraints"].append({"name": f"{before}-before-{after}", "kind": "hard",
            "expression": {"kind": "precedence", "before": before, "after": after}})
    config["system_support_goal_ids"] = [goal.name for goal in intent.goals.get_items() if goal.kind != "point"]
