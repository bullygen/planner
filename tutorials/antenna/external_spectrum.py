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

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate, ScenarioWorkflow
from mission_planner.app.registry import engine_spec
from mission_planner.domain import ExperimentIntent, ScienceEvaluation, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.instrumentation.radiometry import radiometer_sigma
from mission_planner.ports.execution_measurements import measured_engine_method
from mission_planner.ports.runtime_budget import check_budget
from mission_planner.storage.local_project_store import digest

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


def _number(value, *, positive=False, unknown=False):
    if value is None and unknown:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or positive and value <= 0:
        raise PlannerError('SPECTRUM_INPUT', 'Нужно конечное число с допустимым знаком')
    return float(value)


class Controlled:
    """Общий бюджет и остановка worker без зависимости от браузера."""
    def bind_run_control(self, control):
        self.control = control

    def check_control(self):
        control = getattr(self, 'control', None)
        if control is not None:
            control.check()
        else:
            check_budget()


class SpectrumObservation(Controlled):
    """Синтетические измерения только подтверждённых L3 интервалов одной станции."""
    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_PACKAGES = ('scipy', 'numpy', 'asc-mission-planner')

    def __init__(self):
        self.spec = engine_spec(type(self), 'observation', 'example-spectrum-observation', data_schema=DATA_SCHEMA)

    def exposure_actions(self, schedule):
        """ID научных сканов; служебных действий в знаменателе нет."""
        return [action.name for action in schedule.actions if action.kind == 'science_scan']

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        """Вернуть записи в Jy, Hz и s; один seed/ID задаёт один независимый шум."""
        self.check_control()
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
        eligible = set(self.exposure_actions(execution.schedule))
        planned = {action.name: action for action in execution.schedule.actions}
        if len(eligible) > 64:
            raise PlannerError('SPECTRUM_INPUT', 'Учебный пример ограничен 64 сканами')
        rows, excluded, seen = [], [], set()
        for action in sorted(execution.executed_actions, key=lambda item: (item.start_s, item.name)):
            self.check_control()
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
        return SyntheticDataset(name='spectrum-' + execution.name, scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), records=rows, arrays=arrays, fidelity='synthetic_radiometer',
            provenance={'engine': self.spec.to_dict(), 'seed': seed, 'measurement_hash': digest({'records': rows, 'arrays': arrays}),
                'demonstration': True, 'hardware_certified': False, 'twin_success': execution.success,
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


class SpectrumScience(Controlled):
    """Обработка только измерений; генератор и истинный спектр не вызываются."""
    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_PACKAGES = ('scipy', 'numpy', 'asc-mission-planner')

    def __init__(self):
        self.spec = engine_spec(type(self), 'science', 'example-spectrum-fit', data_schema=DATA_SCHEMA)

    def infer(self, dataset):
        """Вернуть оценки, локальную ковариацию и честный статус отсутствия данных/ранга."""
        from jsonschema import Draft202012Validator
        Draft202012Validator(DATA_SCHEMA).validate(dataset.to_dict())
        if dataset.provenance.get('measurement_hash') != digest({'records': dataset.records, 'arrays': dataset.arrays}):
            raise PlannerError('SCIENCE_DATA_CHANGED', 'Записи, единицы или опорная частота изменились')
        if len({row['observation_id'] for row in dataset.records}) != len(dataset.records):
            raise PlannerError('SCIENCE_DATA_INVALID', 'Повторное измерение одного наблюдения')
        if len({(row['station_id'], row['target_id']) for row in dataset.records}) > 1:
            raise PlannerError('SCIENCE_DATA_INVALID', 'Нельзя объединять разные источники или приёмники')
        result = fit_spectrum(dataset.records, dataset.arrays['reference_hz'], control=self.check_control)
        amplitude, index = result['estimate'] or [None, None]
        covariance = result['covariance']
        metrics = {'observations': len(dataset.records), 'reference_flux_jy': amplitude, 'spectral_index': index,
            'flux_sigma_jy': math.sqrt(covariance[0][0]) if covariance is not None else None,
            'index_sigma': math.sqrt(covariance[1][1]) if covariance is not None else None,
            'rank': result['rank'], 'dof': result['dof'], 'chi_square': result['chi_square']}
        return ScienceEvaluation(name='fit-' + dataset.name, metrics=metrics,
            metric_units={key: 'Jy' if key in {'reference_flux_jy', 'flux_sigma_jy'} else '1' for key in metrics},
            inference=result, fidelity='synthetic_radiometer',
            applicability=['Constant source, one ideal calibrated station, independent known Gaussian noise',
                'Local covariance of nonlinear fit; not empirical error or hardware certification'],
            provenance={'engine': self.spec.to_dict(), 'schedule_hash': dataset.schedule_hash,
                'measurement_hash': dataset.provenance['measurement_hash'], 'hardware_certified': False})

    def evaluation_status(self, scenario, result):
        missing = [item['metric'] for item in scenario.config.get('objectives', [])
                   if item['source'] == 'science' and result.metrics.get(item['metric']) is None]
        return {'feasibility_reason': 'SPECTRUM_UNIDENTIFIED', 'unavailable_metrics': missing} if missing else {}


def example_intent(*, seed=42, science=False):
    """Три наблюдения одного источника; внешний L4 подключается только явно."""
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(seed=seed, scan_count=3)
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


def register_engines(registry, *, artifact_store=None, project_id=None):
    registry.register(SpectrumObservation())
    registry.register(SpectrumScience())


def prepare_workflow(name, source, operation, attributes, configuration):
    if name != WORKFLOW or configuration is not None:
        raise PlannerError('SCENARIO_INPUT', 'Нужны вход ExperimentIntent и параметры операции')
    return [(operation or 'evaluate', attributes)]


def application_plugin():
    return ApplicationPlugin(name=WORKFLOW, register_engines=register_engines,
        examples={WORKFLOW: ExampleTemplate(title='Спектр постоянного источника через SciPy', factory=example_intent,
            instruction='Три скана; science=True явно подключает внешний генератор и обработчик.')},
        scenario_workflows={WORKFLOW: ScenarioWorkflow(input_type=ExperimentIntent, prepare=prepare_workflow)})


def example_planner(*, science=False):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from mission_planner.scenarios.builtin import application_plugin as builtins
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
