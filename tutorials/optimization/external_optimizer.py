"""Адаптер внешнего scipy.optimize.differential_evolution к обычному L1.

Алгоритм принадлежит SciPy. Здесь только объявление параметров, перевод
вариантов через DecisionCodec и получение настоящих оценок планировщика.
Пример ограничен одним критерием и антенной областью; наука выключена.
"""
import argparse
import json
import math
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory

from scipy.optimize import differential_evolution

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.provenance import software_manifest
from mission_planner.app.registry import engine_spec, implementation_manifest
from mission_planner.domain.objectives import objective_units
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec, EvaluationCache
from mission_planner.ports.engines import OuterEngine


class _CallbackFailure(Exception):
    """Перенести предметную ошибку через SciPy, который оборачивает ValueError."""

    def __init__(self, original):
        self.original = original
        self.original_cause = original.__cause__
        super().__init__(str(original))


def _preserve_planner_error(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PlannerError as error:
            raise _CallbackFailure(error) from error
    return wrapped


class ScipyPlanOptimizer(OuterEngine):
    """Однокритериальная дифференциальная эволюция с проверенным L2–L4 evaluator."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_PACKAGES = ('scipy', 'asc-mission-planner')

    def __init__(self):
        self.spec = engine_spec(type(self), 'outer', 'example-scipy-de',
            optimizer_modes={'pareto': {'type': 'object', 'properties': {
                'maxiter': {'type': 'integer', 'minimum': 0, 'maximum': 10, 'default': 1},
                'popsize': {'type': 'integer', 'minimum': 5, 'maximum': 50, 'default': 5}},
                'additionalProperties': False}})

    def optimize(self, intent, variables, evaluator, directory, *, mode='pareto',
                 maxiter=1, popsize=5, control=None, progress=None):
        """Вернуть лучший из реально оценённых вариантов и сведения об остановке.

        Непригодный вариант получает внутреннюю бесконечную стоимость SciPy;
        эта стоимость не публикуется как физическая метрика. Повтор запуска
        с тем же seed и входами переиспользует сохранённые оценки, а шаги
        алгоритма SciPy выполняются заново.
        """
        specs = intent.scenario.config.get('objectives', [])
        units = objective_units(intent.scenario)
        if mode != 'pareto' or len(specs) != 1:
            raise PlannerError('OPTIMIZER_OBJECTIVE_UNSUPPORTED', 'Этот адаптер требует один критерий и mode=pareto')
        if type(maxiter) is not int or not 0 <= maxiter <= 10 or type(popsize) is not int or not 5 <= popsize <= 50:
            raise PlannerError('OPTIMIZER_PARAMETERS_INVALID', 'Нужны целые maxiter 0..10 и popsize 5..50')
        codec = DecisionCodec(intent, variables)
        cache = EvaluationCache(Path(directory) / 'evaluations', versions={
            'software': software_manifest(), 'optimizer': implementation_manifest(type(self))})
        objective = specs[0]
        direction = 1 if objective['direction'] == 'min' else -1
        evaluated = {}

        @_preserve_planner_error
        def cost(vector):
            if control:
                control()
            variant = codec.decode(vector)
            evaluation, key = cache.evaluate(variant, evaluator)
            score = math.inf
            point = None
            if evaluation.feasible:
                actual = codec.repaired(vector, evaluation)
                score = direction * evaluation.objectives[objective['name']]
                point = {'cache_key': key, 'schedule': evaluation.schedule.name,
                         'objectives': evaluation.objectives, 'objective_units': evaluation.objective_units,
                         'requested_vector': [float(value) for value in vector],
                         'decision_vector': actual.tolist()}
            evaluated[key] = (score, point)
            if progress:
                progress({'stage': 'external_l1', 'evaluation_count': len(evaluated)})
            return score

        @_preserve_planner_error
        def after_generation(vector, convergence):
            if control:
                control()
            return False

        try:
            result = differential_evolution(cost, list(zip(codec.lower, codec.upper)),
                maxiter=maxiter, popsize=popsize, rng=intent.seed, polish=False, workers=1,
                integrality=[variable.get('type') == 'int' for variable in variables],
                callback=after_generation)
        except _CallbackFailure as error:
            raise error.original from error.original_cause
        feasible = [(score, point) for score, point in evaluated.values() if point is not None]
        best = min((score for score, _ in feasible), default=math.inf)
        front = [point for score, point in feasible if score == best]
        return {'front': front, 'feasible_count': len(feasible), 'evaluation_count': len(evaluated),
                'objective_units': units, 'engine': 'scipy.differential_evolution',
                'optimizer_converged': bool(result.success), 'termination': str(result.message),
                'optimizer_function_calls': int(result.nfev), 'global_optimum_proven': False,
                'resume': 'deterministic algorithm replay with cached physical evaluations'}


def register_engines(registry, *, artifact_store=None, project_id=None):
    """Добавить внешний алгоритм под своим именем, сохранив общие вычислители."""
    registry.register(ScipyPlanOptimizer())


def application_plugin():
    """Фабрика для entry point mission_planner.plugins."""
    return ApplicationPlugin(name='example-scipy-optimizer', register_engines=register_engines)


def example_intent():
    """Один антенный скан, явный критерий размещённой экспозиции и диапазон 20..25 s."""
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(scan_count=1)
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
    from mission_planner.scenarios.builtin import application_plugin as builtins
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
