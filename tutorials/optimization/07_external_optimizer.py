"""Адаптер внешнего scipy.optimize.differential_evolution к обычному L1.

Алгоритм принадлежит SciPy. Здесь только объявление параметров, перевод
вариантов через DecisionCodec и получение настоящих оценок планировщика.
Пример ограничен одним критерием и антенной областью; наука выключена.
"""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from scipy.optimize import differential_evolution

from mission_planner.errors import PlannerError
from mission_planner.integration import Module, plugin
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec


import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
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


def optimize(intent, context):
    """Выбрать лучший вариант через реальный scipy.optimize.differential_evolution."""
    specs = intent.scenario.config.get('objectives', [])
    if context.inputs['mode'] != 'pareto' or len(specs) != 1:
        raise PlannerError('OPTIMIZER_OBJECTIVE_UNSUPPORTED', 'Этот адаптер требует один критерий и mode=pareto')
    variables = context.inputs['variables']
    codec = DecisionCodec(intent, variables)
    objective = specs[0]
    direction = 1 if objective['direction'] == 'min' else -1
    best, best_score, vectors = None, math.inf, None

    def cost(vector):
        nonlocal best, best_score, vectors
        evaluation = context.evaluate(codec.decode(vector))
        if not evaluation.feasible:
            return math.inf  # Внутренняя стоимость SciPy, не научное измерение.
        score = direction * evaluation.objectives[objective['name']]
        if score < best_score:
            best, best_score = evaluation, score
            vectors = {'requested_vector': [float(value) for value in vector],
                       'decision_vector': codec.repaired(vector, evaluation).tolist()}
        return score

    def after_generation(vector, convergence):
        context.check()
        return False

    result = context.call_algorithm(differential_evolution, cost, list(zip(codec.lower, codec.upper)),
        maxiter=context.parameters['maxiter'], popsize=context.parameters['popsize'],
        rng=intent.seed, polish=False, workers=1,
        integrality=[variable.get('type') == 'int' for variable in variables],
        callback=after_generation)
    summary = context.front([best] if best is not None else [],
        engine='scipy.differential_evolution', optimizer_converged=bool(result.success),
        termination=str(result.message), optimizer_function_calls=int(result.nfev),
        global_optimum_proven=False, resume='deterministic algorithm replay with cached physical evaluations')
    if vectors is not None:
        summary['front'][0].update(vectors)
    return summary


optimizer_module = Module('example-scipy-de', 'L1', optimize, ('antennaarray',),
    packages=('scipy', 'asc-mission-planner'),
    parameters={'type': 'object', 'properties': {
        'maxiter': {'type': 'integer', 'minimum': 0, 'maximum': 10, 'default': 1,
                    'title': 'Число поколений', 'x-unit': '1'},
        'popsize': {'type': 'integer', 'minimum': 5, 'maximum': 50, 'default': 5,
                   'title': 'Размер популяции на переменную', 'x-unit': '1'}},
        'additionalProperties': False})
ScipyPlanOptimizer = optimizer_module.engine
application_plugin = plugin(optimizer_module, name='example-scipy-optimizer')


def example_intent():
    """Один антенный скан, явный критерий размещённой экспозиции и диапазон 20..25 s."""
    intent = build_antenna_input(scan_count=1)
    intent.scenario.profile.outer = 'example-scipy-de'
    intent.scenario.config['objectives'] = [
        {'name': 'exposure', 'source': 'planning', 'metric': 'scheduled_time_s',
         'direction': 'max', 'unit': 's'}]
    variables = [{'kind': 'duration', 'goal_id': intent.goals.get_items()[0].name,
                  'bounds': [20, 25]}]
    return intent, variables


def run_example(directory):
    """Выполнить настоящий малый поиск и вернуть результат и планировщик."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from mission_planner.plugins.builtin import application_plugin as builtins
    intent, variables = example_intent()
    project = MissionProject(name='external-scipy-search')
    project.add_item(intent)
    planner = MissionPlanner(project, plugins=(builtins(), application_plugin()), run_directory=Path(directory))
    result = planner.optimize(intent, variables=variables, parameters={'maxiter': 1, 'popsize': 5})
    return result, planner


def main():
    """Сохранить результат и кэш при --output; иначе использовать временный каталог."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output:
        result, _ = run_example(args.output / 'run')
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / 'result.json').write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + '\n')
    else:
        with TemporaryDirectory(prefix='external-l1-example-') as directory:
            result, _ = run_example(directory)
    print(json.dumps({'engine': result.results['engine'],
        'evaluation_count': result.results['evaluation_count'],
        'front': [point['objectives'] for point in result.results['front']],
        'global_optimum_proven': result.results['global_optimum_proven']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
