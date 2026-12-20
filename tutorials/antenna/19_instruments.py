"""Одна динамическая антенна и два явно размещённых радиометра.

Программа опыта находится здесь. В библиотеке нет фабрики этого опыта.
L2/L3 рассчитывают общую механику, а два отдельных вызова зарегистрированной
модели приёмника получают собственные параметры и сохраняют измерения для L4.
Все числа учебные: общая ось/опорная точка, известный постоянный поток,
независимые Gaussian ошибки, без калибровочного дрейфа и переключения трактов.
Это синтетический пример; он не подтверждает реальные приборы или ПВЗ.
"""

import hashlib
import json
import math

import erfa
import numpy as np

from planner.client.project_inputs import preparation_context, write_prepared_inputs
from planner import MissionPlanner
from planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from planner.errors import PlannerError
from planner.integration import Module, notebook_plugins, plugin
from planner.physics.astrometry.geometry import times
from planner.physics.instrumentation.radiometry import radiometer_sigma
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument
from planner.plugins.experiment.composition import compose_experiment

PARAMETERS = {'type': 'object', 'properties': {
    'mode': {'type': 'string', 'enum': ['total', 'difference'], 'default': 'total',
             'x-enum-labels': {'total': 'Полный поток', 'difference': 'Разность с опорой'}},
    'on': {'type': 'array', 'minItems': 1, 'uniqueItems': True, 'items': {'type': 'string'}},
    'reference': {'type': 'string', 'minLength': 1},
    'true_flux_jy': {'type': ['number', 'null'], 'minimum': 0, 'x-unit': 'Jy'},
    'sefd_jy': {'type': ['number', 'null'], 'exclusiveMinimum': 0, 'x-unit': 'Jy'},
    'bandwidth_hz': {'type': ['number', 'null'], 'exclusiveMinimum': 0, 'x-unit': 'Hz'},
    'polarizations': {'type': ['integer', 'null'], 'enum': [1, 2, None]},
    'efficiency': {'type': ['number', 'null'], 'exclusiveMinimum': 0, 'maximum': 1},
}, 'if': {'required': ['mode'], 'properties': {'mode': {'const': 'difference'}}}, 'then': {'required': ['on', 'reference']},
    'required': ['true_flux_jy', 'sefd_jy', 'bandwidth_hz', 'polarizations', 'efficiency'], 'additionalProperties': False}
DATA_SCHEMA = {'type': 'object', 'required': ['records', 'arrays'], 'properties': {
    'records': {'type': 'array', 'items': {'type': 'object', 'required': [
        'instrument_id', 'action_id', 'start_s', 'exposure_s', 'flux_jy', 'sigma_jy'], 'properties': {
        'instrument_id': {'type': 'string'}, 'action_id': {'type': 'string'},
        'start_s': {'type': 'number'}, 'exposure_s': {'type': 'number', 'exclusiveMinimum': 0},
        'flux_jy': {'type': 'number'}, 'sigma_jy': {'type': 'number', 'exclusiveMinimum': 0},
    }, 'additionalProperties': False}},
    'arrays': {'type': 'object'},
}}


def generate(execution, context):
    """Отклик одного приёмника; используется имеющаяся радиометрическая формула."""
    selection = execution.provenance.get('instrument_selection')
    if not isinstance(selection, dict) or not selection.get('instrument_id'):
        raise PlannerError('INSTRUMENT_CONTEXT_REQUIRED', 'Выберите прибор через synthesize_instrument')
    identity = selection['instrument_id']
    config = context.parameters
    missing = [name for name, value in config.items() if value is None]
    rows, excluded = [], []
    eligible = set(context.exposure_actions())
    comparison = {}
    if config.get('mode') == 'difference':
        # Каждой заявке должна соответствовать одна фактически исполненная экспозиция.
        requested = [*config['on'], config['reference']]
        selected = [a for a in execution.executed_actions if a.name in eligible and a.goal_id in requested]
        if (config['reference'] in config['on'] or len(selected) != len(requested)
                or {a.goal_id for a in selected} != set(requested)):
            raise PlannerError('INSTRUMENT_EXECUTION_SCOPE', 'Требуются рабочие экспозиции и отдельная исполненная опора')
        eligible = {a.name for a in selected}
        comparison['reference_action'] = next(a.name for a in selected if a.goal_id == config['reference'])
    for action in execution.executed_actions:
        context.check()
        if action.name not in eligible:
            continue
        if identity not in action.parameters.get('instrument_ids', []):
            raise PlannerError('INSTRUMENT_CONTEXT_REQUIRED', 'Экспозиция не принадлежит прибору')
        if missing:
            excluded.append({'action_id': action.name, 'reason': 'unknown_source_or_receiver', 'fields': missing})
            continue
        sigma = radiometer_sigma(sefd_jy=config['sefd_jy'], bandwidth_hz=config['bandwidth_hz'],
            polarizations=config['polarizations'], efficiency=config['efficiency'], integration_s=action.duration_s)
        local_seed = int.from_bytes(hashlib.sha256(f'{context.seed}:{identity}:{action.name}'.encode()).digest()[:16], 'big')
        rng = np.random.default_rng(local_seed)
        rows.append({'instrument_id': identity, 'action_id': action.name, 'start_s': action.start_s,
            'exposure_s': action.duration_s, 'flux_jy': float(rng.normal(config['true_flux_jy'], sigma)), 'sigma_jy': sigma})
    return context.dataset(records=rows, arrays={**comparison, 'format': 'tutorial-instrument-radiometry-1.0',
        'units': {'start_s': 's', 'exposure_s': 's', 'flux_jy': 'Jy', 'sigma_jy': 'Jy'}, 'excluded': excluded},
        fidelity='synthetic_radiometer', provenance={'synthetic': True, 'hardware_certified': False,
            'assumptions': 'constant flux; known baseline; independent receiver noise; no gain drift'})


def infer(dataset, context):
    """Оценить постоянный поток по данным, не читая true_flux_jy генератора."""
    context.check()
    reference = dataset.arrays.get('reference_action')
    rows = [r for r in dataset.records if r['action_id'] != reference]
    if rows:
        weights = np.array([1. / row['sigma_jy'] ** 2 for row in rows])
        flux = float(np.average([row['flux_jy'] for row in rows], weights=weights))
        sigma = float(1. / np.sqrt(weights.sum()))
        if reference is not None:
            # Вычесть общую опору один раз. Её шум не уменьшается с числом рабочих экспозиций.
            off, = [r for r in dataset.records if r['action_id'] == reference]
            flux -= off['flux_jy']
            sigma = math.hypot(sigma, off['sigma_jy'])
    else:
        flux = sigma = None
    metric = 'flux_difference' if reference is not None else 'flux'
    return context.science(metrics={metric: flux, metric + '_sigma': sigma}, units={metric: 'Jy', metric + '_sigma': 'Jy'},
        inference={'status': 'ESTIMATED' if rows else 'NO_DATA', 'observations': len(rows)},
        fidelity='synthetic_radiometer', provenance={'hardware_certified': False},
        applicability=['Known independent Gaussian variance and constant source; no empirical validation'])


OBSERVER = Module('example-mounted-radiometer', 'L4.generate', generate, ('antennaarray',),
    parameters=PARAMETERS, data_schema=DATA_SCHEMA, observation_kinds=('science_scan',),
    packages=('numpy', 'asc-mission-planner'), instrument_selection=True)
ESTIMATOR = Module('example-mounted-flux', 'L4.infer', infer, ('antennaarray',),
    data_schema=DATA_SCHEMA, packages=('numpy',))


def application_plugin():
    """Устанавливаемый провайдер содержит модели, но не запускает программу опыта."""
    return plugin(OBSERVER, ESTIMATOR, name='example-mounted-instruments')


def build_world():
    """Явная пользовательская конфигурация; не импортирует соседние примеры."""
    epoch = '2026-10-09T00:00:00Z'
    instant = times(epoch, 0., 0.)  # Учебный dut1=0, не подмена реальной таблицы EOP.
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    scene = ScenarioSnapshot(name='mechanical-conditions', scenario='antennaarray', frame='ICRF',
        epoch_utc=epoch, horizon_s=180., time_quantum_s=5., seed=42, sandbox=True,
        profile=EngineProfile(name='carrier-dynamics', scheduler='gds', twin='antenna'), config={
            'stations': [{'station_id': 'dish', 'name': 'Учебная антенна',
                'ecef_m': erfa.gd2gc(1, math.radians(-20.), math.radians(40.), 100.).tolist(),
                'initial_state': {'az_deg': 180., 'el_deg': 45.},
                'az_limits_deg': [-180., 540.], 'el_limits_deg': [5., 90.], 'min_elevation_deg': 10.,
                'max_az_speed_deg_s': 10., 'max_el_speed_deg_s': 10.,
                'az_acceleration_deg_s2': 5., 'el_acceleration_deg_s2': 5., 'settle_s': 2.,
                'provenance': {'kind': 'synthetic', 'hardware_certified': False}}],
            'sources': [{'source_id': 'target', 'ra_rad': (meridian - .65) % (2 * math.pi),
                'dec_rad': math.radians(10.), 'frame': 'ICRF', 'enabled': True}],
            'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.},
            'minimum_stations_per_science_scan': 1, 'scan_duration_range_s': [20., 30.],
            'geometry_step_s': 5., 'gds': {'iterations': 300, 'restarts': 2, 'repair_steps': 80, 'seed': 42},
            'planning_metrics': {'action_kinds': ['science_scan']},
            'objectives': [{'name': 'observing_time', 'source': 'planning', 'metric': 'scheduled_time_s', 'unit': 's', 'direction': 'max'}],
        })
    source = ExperimentIntent(name='carrier-and-instruments', scenario=scene, goals=Goals(name='no-old-program'), seed=42)
    for identity, sefd in [('receiver_a', 1000.), ('receiver_b', 2000.)]:
        source = attach_observing_instrument(source, instrument_id=identity, title=identity, carrier_id='dish',
            # Обоим приёмникам задана одна опорная точка и общая ось наблюдения.
            position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.],
            observation_contract={'available': True, 'unavailable': [], 'exclusive_resources': []},
            measurement_model={'observation': OBSERVER.name, 'science': ESTIMATOR.name,
                'parameters': {'true_flux_jy': 2., 'sefd_jy': sefd, 'bandwidth_hz': 1e6,
                               'polarizations': 1, 'efficiency': 1.}})
    names = ['receiver_a', 'receiver_b']
    system = compose_experiment('user-program', system_id='two-receivers', epoch_utc=epoch, horizon_s=180.,
        components=[{'id': 'dish', 'kind': 'antenna', 'title': 'Динамический носитель', 'roles': ['carrier']},
                    {'id': 'target', 'kind': 'sky_source', 'title': 'Источник', 'roles': ['target']},
                    *[{'id': name, 'kind': 'receiver', 'title': name, 'roles': ['instrument']} for name in names]],
        mounts=[{'instrument_id': name, 'carrier_id': 'dish', 'position_m': [0., 0., 0.],
                 'quaternion_wxyz': [1., 0., 0., 0.]} for name in names],
        model_bindings=[{'component_id': 'dish', 'input_ref': source.name, 'object_id': 'station:dish'},
                        {'component_id': 'target', 'input_ref': source.name, 'object_id': 'source:target'},
                        *[{'component_id': name, 'input_ref': source.name, 'object_id': 'instrument:' + name} for name in names]],
        observations=[])
    return source, system


def build_goals(*, count=1, duration_s=20.):
    """Каждая заявка задаёт цель, два приёмника и длительность общей экспозиции."""
    if type(count) is not int or count < 0:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'count должен быть неотрицательным целым числом', field='count')
    return [{'id': 'common-exposure' if index == 0 else f'exposure-{index:05d}',
             'target_id': 'target', 'instrument_ids': ['receiver_a', 'receiver_b'],
             'duration_s': duration_s}
            for index in range(count)]


def build_inputs(*, count=1):
    """Собрать явный мир и коллекцию целей; совместимая точка подготовки входов."""
    source, system = build_world()
    rows = build_goals(count=count)
    horizon_s = max(source.scenario.horizon_s, sum(row['duration_s'] for row in rows))
    source.scenario.horizon_s = horizon_s
    system.data['horizon_s'] = horizon_s
    system.data['observations'] = rows
    return source, system


def build_project(*, count=1):
    """Обычный MissionProject: физические входы и программа пользователя."""
    source, system = build_inputs(count=count)
    project = MissionProject(name='mounted-instruments-tutorial')
    project.add_item(source)
    project.add_item(system)
    return project


def run_experiment(planner, project):
    """Последовательность MissionPlanner; нет собственного сценарного executor."""
    system = project.get_item('user-program')
    # aps:region simulation v2
    # aps:node bind
    bound = planner.run_task(system, task='bind_experiment_system')
    # aps:node compile
    program = planner.run_task(bound, task='compile_experiment_system')
    # aps:node plan
    plan = planner.schedule(program)
    # aps:node execute
    execution = planner.simulate(plan)
    # aps:end simulation
    products = []
    # Для каждого приёмника используем его измерительную модель и seed шума.
    for identity, seed in [('receiver_a', 17), ('receiver_b', 23)]:
        data = planner.run_task(execution, task='synthesize_instrument', instrument_id=identity, seed=seed)
        science = planner.infer(data)
        products.append({'instrument_id': identity, 'records': data.records,
            'measurement_origin': data.provenance['instrument_measurement'], 'metrics': science.metrics,
            'units': science.metric_units})
    return execution, products


def analyze_results(execution, products):
    """Свободная постобработка. Здесь можно писать свой анализ и графики."""
    return {'mechanical_success': execution.success, 'carrier_states': len(execution.final_state),
            'executed_actions': len(execution.executed_actions), 'instruments': products,
            'synthetic': True, 'hardware_certified': False}


def main(*, installed_provider=False, count=1):
    project = build_project(count=count)
    # При установленном provider wheel используются его entry point и обычный
    # MissionPlanner(project); notebook_plugins нужен только для этой открытой копии.
    plugins = None if installed_provider else notebook_plugins(OBSERVER, ESTIMATOR)
    with MissionPlanner(project, plugins=plugins) as planner:
        execution, products = run_experiment(planner, project)
        return analyze_results(execution, products)


def cli():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed-provider', action='store_true', help='Использовать установленный wheel моделей')
    parser.add_argument('--scans', type=int, default=1, help='Число экспозиций двух радиометров в общей программе')
    parser.add_argument('--prepare-output', help='Сохранить только конфигурации мира/целей; планирование и L3/L4 не запускаются')
    options = parser.parse_args()
    if options.prepare_output:
        from pathlib import Path
        project = build_project(count=options.scans)
        # Открытый транспорт для обычных MSB configure, не новый исполнитель опыта.
        # Порядок явный: вход динамики/приборов перед составом, который на него ссылается.
        Path(options.prepare_output).write_text(json.dumps({'format_id': 'aps-prepared-configurations-1.0',
            'entities': [item.to_dict() for item in project.get_items()]}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(main(installed_provider=options.installed_provider, count=options.scans), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    context = preparation_context()
    if context is None:
        cli()
    else:
        options = json.loads(context['argv'][1]) if len(context['argv']) == 2 else {}
        project = build_project(**options)
        # Имена страниц явно объявлены в выходах задания; их порядок задаёт порядок сканов.
        pages = sorted(name for name in context['outputs'] if name.startswith('observations-'))
        paged = {('entities', 'user-program', 'observations'): pages} if pages else None
        write_prepared_inputs(project, context, {'physical':'carrier-and-instruments', 'world':'user-program'},
                              page_outputs=paged)
