"""Внешний L4: радиометрические измерения и степенной спектр через SciPy.

Одна идеальная калиброванная станция измеряет постоянный источник в нескольких
диапазонах. Движение подтверждает антенный L3, шум и обратную задачу — SciPy.
Пример не рассчитывает задержки, видности, смену приёмника или калибровку.
"""
import hashlib
import math

import numpy as np
from scipy.linalg import svd
from scipy.optimize import least_squares
from scipy.stats import norm

from mission_planner.app.extensions import ExampleTemplate
from mission_planner.domain import ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.integration import Module, plugin
from mission_planner.physics.instrumentation.radiometry import radiometer_sigma
from mission_planner.ports.runtime_budget import check_budget

WORKFLOW = 'example-external-spectrum'
FORMAT = 'external-power-law-spectrum-1.0'
UNITS = {'frequency_hz': 'Hz', 'flux_jy': 'Jy', 'sigma_jy': 'Jy', 'exposure_s': 's', 'start_s': 's'}
ROW = {'type': 'object', 'required': ['observation_id', 'goal_id', 'target_id', 'station_id', *UNITS],
    'additionalProperties': False, 'properties': {
        **{key: {'type': 'string', 'minLength': 1} for key in ('observation_id', 'goal_id', 'target_id', 'station_id')},
        **{key: {'type': 'number', 'exclusiveMinimum': 0} for key in ('frequency_hz', 'sigma_jy', 'exposure_s')},
        'start_s': {'type': 'number', 'minimum': 0}, 'flux_jy': {'type': 'number'}}}
DATA_SCHEMA = {'type': 'object', 'required': ['records', 'arrays'], 'properties': {
    'records': {'type': 'array', 'maxItems': 64, 'items': ROW},
    'arrays': {'type': 'object', 'required': ['schema_version', 'units', 'reference_hz', 'excluded'],
        'additionalProperties': False, 'properties': {
            'schema_version': {'const': FORMAT}, 'units': {'const': UNITS},
            'reference_hz': {'type': 'number', 'exclusiveMinimum': 0},
            'excluded': {'type': 'array', 'items': {'type': 'object'}}}}}}


import erfa
from mission_planner.domain import (
    EngineProfile,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_experiment(*, seed=42, scan_count=8):
    """Явные входы этого опыта: три антенны, четыре источника и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def _number(value, *, positive=False, unknown=False):
    if value is None and unknown:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or positive and value <= 0:
        raise PlannerError('SPECTRUM_INPUT', 'Нужно конечное число с допустимым знаком')
    return float(value)


def generate(execution, context):
    """Вернуть записи в Jy, Hz и s; один seed/ID задаёт один независимый шум."""
    seed = context.seed
    context.check()
    if type(seed) is not int or seed < 0:
        raise PlannerError('SCIENCE_SEED_INVALID', 'Нужен неотрицательный целый seed')
    config = execution.schedule.scenario.config.get('external_spectrum')
    if not isinstance(config, dict):
        raise PlannerError('SPECTRUM_INPUT', 'Нужна явная конфигурация external_spectrum')
    required = {'station_id', 'target_id', 'reference_hz', 'true_flux_jy', 'true_index',
                'sefd_jy', 'bandwidth_hz', 'polarizations', 'efficiency'}
    if set(config) != required:
        raise PlannerError('SPECTRUM_INPUT', 'Задайте все физические входы, неизвестные — None')
    reference = _number(config['reference_hz'], positive=True)
    flux = _number(config['true_flux_jy'], positive=True, unknown=True)
    index = _number(config['true_index'], unknown=True)
    receiver = {name: config[name] for name in ('sefd_jy', 'bandwidth_hz', 'polarizations', 'efficiency')}
    for name in ('sefd_jy', 'bandwidth_hz', 'efficiency'):
        _number(receiver[name], positive=True, unknown=True)
    if (receiver['efficiency'] is not None and receiver['efficiency'] > 1
            or receiver['polarizations'] is not None and
            (type(receiver['polarizations']) is not int or receiver['polarizations'] not in (1, 2))
            or index is not None and not -10 < index < 10
            or any(not isinstance(config[name], str) or not config[name] for name in ('station_id', 'target_id'))):
        raise PlannerError('SPECTRUM_INPUT', 'Недопустимый приёмник, индекс, источник или станция')
    unknown = flux is None or index is None or any(value is None for value in receiver.values())
    if not unknown:
        radiometer_sigma(**receiver, integration_s=1.)  # Проверка явных физических единиц/диапазонов.
    eligible = set(context.exposure_actions())
    planned = {action.name: action for action in execution.schedule.actions}
    if len(eligible) > 64:
        raise PlannerError('SPECTRUM_INPUT', 'Учебный пример ограничен 64 сканами')
    rows, excluded, seen = [], [], set()
    for action in sorted(execution.executed_actions, key=lambda item: (item.start_s, item.name)):
        context.check()
        if action.name not in planned or action.name in seen:
            raise PlannerError('SPECTRUM_EXECUTION_INVALID', 'Повторное или неизвестное исполненное действие')
        seen.add(action.name)
        original = planned[action.name]
        if (any(getattr(action, field) != getattr(original, field)
                for field in ('goal_id', 'kind', 'target_id', 'resources', 'parameters'))
                or action.start_s < original.start_s or action.get_end_s() > original.get_end_s()):
            raise PlannerError('SPECTRUM_EXECUTION_INVALID', 'Исполнение не соответствует исходному наблюдению')
        if action.name not in eligible:
            continue
        if action.target_id != config['target_id'] or config['station_id'] not in action.resources:
            raise PlannerError('SPECTRUM_INPUT', 'Выбранные источник и станция должны участвовать в каждом скане')
        frequency = _number(action.parameters.get('frequency_hz'), positive=True)
        if not .1 <= frequency / reference <= 10:
            raise PlannerError('SPECTRUM_INPUT', 'Частоты должны лежать в диапазоне 0.1..10 от опорной')
        if unknown:
            excluded.append({'observation_id': action.name, 'reason': 'unknown_source_or_receiver'})
            continue
        sigma = radiometer_sigma(**receiver, integration_s=action.duration_s)
        expected = flux * (frequency / reference)**index
        local_seed = int.from_bytes(hashlib.sha256(f'{seed}:{action.name}'.encode()).digest()[:16], 'big')
        measured = float(norm.rvs(loc=expected, scale=sigma, random_state=np.random.default_rng(local_seed)))
        rows.append({'observation_id': action.name, 'goal_id': action.goal_id, 'target_id': action.target_id,
            'station_id': config['station_id'], 'frequency_hz': frequency, 'flux_jy': measured,
            'sigma_jy': sigma, 'exposure_s': action.duration_s, 'start_s': action.start_s})
    excluded.extend({'observation_id': name, 'reason': 'not_executed'} for name in sorted(eligible - seen))
    arrays = {'schema_version': FORMAT, 'units': dict(UNITS), 'reference_hz': reference, 'excluded': excluded}
    return context.dataset(records=rows, arrays=arrays, fidelity='synthetic_radiometer',
        provenance={'demonstration': True, 'hardware_certified': False, 'twin_success': execution.success,
            'noise': 'independent Gaussian; known variance; seed derived from seed and observation ID',
            'assumptions': 'One ideal calibrated station; constant source; receiver switching time and propagation not modeled'})


def fit_spectrum(records, reference_hz, *, control=None, max_nfev=100):
    """Оценить S0 [Jy] и спектральный индекс по измерениям, без истинных параметров.

    SciPy решает взвешенную нелинейную задачу в (ln(S0/Jy), alpha).
    Ковариация локальная: известные дисперсии, полный ранг и внутреннее решение.
    Границы -20..20 и -10..10 ограничивают область численного примера.
    """
    check = control or check_budget
    check()
    if type(max_nfev) is not int or not 1 <= max_nfev <= 100:
        raise PlannerError('SPECTRUM_INPUT', 'max_nfev должен быть целым 1..100')
    if len(records) > 64:
        raise PlannerError('SPECTRUM_INPUT', 'Не более 64 измерений')
    reference = _number(reference_hz, positive=True)
    result = {'status': 'NO_DATA', 'identifiable': False, 'estimate': None, 'covariance': None,
              'rank': None if records else 0, 'dof': None if records else 0,
              'chi_square': None, 'reduced_chi_square': None,
              'nfev': 0, 'parameter_units': ['Jy', '1'], 'covariance_units': [['Jy2', 'Jy'], ['Jy', '1']]}
    if not records:
        return result
    frequency = np.asarray([_number(row['frequency_hz'], positive=True) for row in records])
    flux = np.asarray([_number(row['flux_jy']) for row in records])
    sigma = np.asarray([_number(row['sigma_jy'], positive=True) for row in records])
    if np.any(frequency / reference < .1) or np.any(frequency / reference > 10):
        raise PlannerError('SPECTRUM_INPUT', 'Частоты выходят за область численного примера')
    x = np.log(frequency / reference)
    if len(np.unique(frequency)) < 2:
        return result | {'status': 'RANK_DEFICIENT', 'rank': 1, 'dof': len(records) - 1}

    def prediction(theta):
        return np.exp(theta[0] + theta[1] * x)

    def residual(theta):
        check()
        return (prediction(theta) - flux) / sigma

    def jacobian(theta):
        return (prediction(theta) / sigma)[:, None] * np.column_stack((np.ones(len(x)), x))

    # Положительное начальное приближение — численная настройка, не prior и не измерение.
    initial = [float(np.clip(np.log(max(float(np.median(flux)), 1e-6)), -19., 19.)), 0.]
    fit = least_squares(residual, initial, jac=jacobian, method='trf', loss='linear',
        bounds=([-20., -10.], [20., 10.]), max_nfev=max_nfev, x_scale=1.,
        ftol=1e-10, xtol=1e-10, gtol=1e-10)
    check()
    result.update(nfev=int(fit.nfev), status='NOT_CONVERGED' if not fit.success else 'BOUNDARY')
    if not fit.success or np.any(fit.active_mask):
        return result
    _, singular, right = svd(fit.jac, full_matrices=False)
    rank = int(np.sum(singular > singular[0] * 1e-10))
    result.update(rank=rank, dof=len(records) - rank)
    if rank < 2:
        return result | {'status': 'RANK_DEFICIENT'}
    covariance_log = (right.T / singular**2) @ right
    amplitude = float(np.exp(fit.x[0]))
    transform = np.diag([amplitude, 1.])
    covariance = transform @ covariance_log @ transform
    chi_square = float(fit.fun @ fit.fun)
    if not np.isfinite(covariance).all() or not math.isfinite(chi_square):
        raise PlannerError('SPECTRUM_NUMERIC_INVALID', 'Неконечная ковариация или невязка')
    return result | {'status': 'IDENTIFIABLE', 'identifiable': True,
        'estimate': [amplitude, float(fit.x[1])], 'covariance': covariance.tolist(),
        'chi_square': chi_square, 'reduced_chi_square': chi_square / result['dof'] if result['dof'] > 0 else None}


def infer(dataset, context):
    """Вернуть оценки, локальную ковариацию и честный статус отсутствия данных/ранга."""
    from jsonschema import Draft202012Validator
    Draft202012Validator(DATA_SCHEMA).validate(dataset.to_dict())
    if len({row['observation_id'] for row in dataset.records}) != len(dataset.records):
        raise PlannerError('SCIENCE_DATA_INVALID', 'Повторное измерение одного наблюдения')
    if len({(row['station_id'], row['target_id']) for row in dataset.records}) > 1:
        raise PlannerError('SCIENCE_DATA_INVALID', 'Нельзя объединять разные источники или приёмники')
    result = fit_spectrum(dataset.records, dataset.arrays['reference_hz'], control=context.check, max_nfev=context.parameters['max_nfev'])
    amplitude, index = result['estimate'] or [None, None]
    covariance = result['covariance']
    metrics = {'observations': len(dataset.records), 'reference_flux_jy': amplitude, 'spectral_index': index,
        'flux_sigma_jy': math.sqrt(covariance[0][0]) if covariance is not None else None,
        'index_sigma': math.sqrt(covariance[1][1]) if covariance is not None else None,
        'rank': result['rank'], 'dof': result['dof'], 'chi_square': result['chi_square']}
    return context.science(metrics=metrics,
        units={key: 'Jy' if key in {'reference_flux_jy', 'flux_sigma_jy'} else '1' for key in metrics},
        inference=result, fidelity='synthetic_radiometer',
        applicability=['Constant source, one ideal calibrated station, independent known Gaussian noise',
            'Local covariance of nonlinear fit; not empirical error or hardware certification'],
        provenance={'hardware_certified': False})


observer_module = Module('example-spectrum-observation', 'L4.generate', generate, ('antennaarray',),
    data_schema=DATA_SCHEMA, observation_kinds=('science_scan',),
    packages=('scipy', 'numpy', 'asc-mission-planner'))
science_module = Module('example-spectrum-fit', 'L4.infer', infer, ('antennaarray',),
    data_schema=DATA_SCHEMA, packages=('scipy', 'numpy', 'asc-mission-planner'),
    parameters={'type': 'object', 'properties': {'max_nfev': {
        'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 100,
        'title': 'Предел вычислений невязок', 'x-unit': '1'}}, 'additionalProperties': False})
SpectrumObservation = observer_module.engine
SpectrumScience = science_module.engine


def example_intent(*, seed=42, science=False):
    """Три наблюдения одного источника; внешний L4 подключается только явно."""
    intent = build_experiment(seed=seed, scan_count=3)
    for goal, frequency in zip(intent.goals.get_items(), (1e9, 2e9, 4e9), strict=True):
        goal.target_id = 'source-0'
        goal.parameters['frequency_hz'] = frequency
    intent.scenario.config['external_spectrum'] = {'station_id': 'synthetic-0', 'target_id': 'source-0',
        'reference_hz': 2e9, 'true_flux_jy': 2., 'true_index': -.7,
        'sefd_jy': 500., 'bandwidth_hz': 1e6, 'polarizations': 2, 'efficiency': .9}
    if science:
        intent.scenario.profile.observation = 'example-spectrum-observation'
        intent.scenario.profile.science = 'example-spectrum-fit'
        intent.scenario.config['objectives'] = [
            {'name': 'spectral_index_uncertainty', 'source': 'science', 'metric': 'index_sigma', 'direction': 'min', 'unit': '1'}]
    return intent



application_plugin = plugin(observer_module, science_module, name=WORKFLOW,
    examples={WORKFLOW: ExampleTemplate(title='Спектр постоянного источника через SciPy', factory=example_intent,
        instruction='Три скана; science=True явно подключает внешний генератор и обработчик.')})


def example_planner(*, science=False):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from mission_planner.plugins.builtin import application_plugin as builtins
    intent = example_intent(science=science)
    project = MissionProject(name='external-spectrum')
    project.add_item(intent)
    return MissionPlanner(project, plugins=(builtins(), application_plugin())), intent


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--science', action='store_true')
    args = parser.parse_args()
    planner, intent = example_planner(science=args.science)
    evaluation = planner.evaluate(intent)
    print({'feasible': evaluation.feasible, 'objectives': evaluation.objectives,
           'metrics': evaluation.science.metrics if evaluation.science is not None else None})
    if not evaluation.feasible:
        raise SystemExit(2)
