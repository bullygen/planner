"""Малые воспроизведения для разработчика GDS; только установленный gds и stdlib.

Один-два действия, горизонт до двух слотов. Не запускает APS, SOAP, обучение
или сеть. Работает с исходным 0.1.0 и сборкой APS: отсутствие нового поля
статистики выводится как null, исключения сохраняют тип и сообщение.
"""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform

import gds
import gds._core


def options(restarts=3):
    """Фиксированные малые пределы, независимо от defaults библиотеки."""
    value = gds.SolverOptions()
    value.seed = 42
    value.iterations, value.restarts, value.repair_steps = 2, restarts, 5
    return value


def schedule(value):
    """Сохранять фактические результаты, включая старое поле iterations."""
    return {"feasible": value.feasible, "assignment": value.assignment,
            "iterations": value.iterations, "stop_reason": value.stop_reason,
            "search_statistics": getattr(value, "search_statistics", None),
            "violations": [{"kind": v.kind, "magnitude": v.magnitude} for v in value.violations]}


def exhaustion():
    """G01: две обязательные работы в одном слоте с ёмкостью один."""
    problem = gds.make_parallel_jobs(1, 1, [1, 1], capacity=1).compile()
    return schedule(gds.solve_gds(problem, options()))


def early_success():
    """G01: первый старт может завершить поиск до заданного лимита восемь."""
    problem = gds.make_parallel_jobs(1, 1, [1], capacity=1).compile()
    return schedule(gds.solve_gds(problem, options(restarts=8)))


def single_action(*, horizon=1, sequence=False):
    """Общая постановка без физической модели и неявных ограничений APS."""
    problem = gds.Problem(horizon)
    resource = gds.Resource()
    resource.name, resource.capacity, resource.sequence = "fixture", 1, sequence
    problem.add_resource(resource)
    action, mode = gds.Action(), gds.Mode()
    action.name, mode.resource, mode.duration = "required", 0, 1
    action.modes = [mode]
    return problem, action


def empty_domain():
    """G03: корректный вход, единственный слот запрещён нулевой пригодностью."""
    problem, action = single_action()
    action.suitability = [0.0]
    problem.add_action(action)
    try:
        problem.compile()
    except Exception as error:
        return {"exception_type": type(error).__name__, "message": str(error)}
    return {"exception_type": None}


def callback_exception():
    """G04: исключение provider возникает внутри настоящего native solve."""
    problem, action = single_action(horizon=2, sequence=True)
    action.windows = [gds.Window(1, 2)]
    problem.add_action(action)
    calls = 0

    def broken(request):
        nonlocal calls
        calls += 1
        raise RuntimeError("GDS_UPSTREAM_FIXTURE: transition provider failed")

    problem.set_transition_provider(broken, "fixture-v1", initial=True)
    compiled = problem.compile()
    try:
        result = gds.solve_gds(compiled, options())
    except Exception as error:
        return {"exception_type": type(error).__name__, "message": str(error),
                "provider_calls": calls, "schedule_returned": False,
                "exception_search_statistics": getattr(error, "search_statistics", None),
                "cache_statistics": compiled.cache_statistics()}
    return {"provider_calls": calls, "schedule_returned": True, "schedule": schedule(result)}


def unit_scaling():
    """G05: единицы объёма памяти меняются согласованно во всём входе."""
    results = {}
    for scale in (1, 1000):
        problem = gds.Problem(1)
        resource = gds.Resource()
        resource.name, resource.capacity = "fixture", 1
        resource.memory_capacity, resource.momentum_limit = scale, 1
        problem.add_resource(resource)
        action = gds.Action()
        action.name = "required"
        modes = [gds.Mode(), gds.Mode()]
        for mode in modes:
            mode.resource, mode.duration = 0, 1
        modes[0].memory = 2 * scale
        modes[1].momentum = [3, 0, 0]
        action.modes = modes
        problem.add_action(action)
        compiled = problem.compile()
        selected = gds.greedy(compiled, options())
        results[str(scale)] = {"candidates": [schedule(compiled.evaluate([i])) for i in range(2)],
                               "selected": schedule(selected),
                               "selected_mode": selected.placements[0].mode}
    return results


def schedule_validator():
    """G06: глобальное правило реально участвует в evaluate и min_conflicts."""
    if not hasattr(gds.Problem, 'set_schedule_validator'):
        return {'supported': False, 'reason': 'Нет публичного callback полного расписания'}
    problem, action = single_action(horizon=2)
    problem.add_action(action)
    calls = 0
    def validate(placements):
        nonlocal calls
        calls += 1
        if placements[0].start == 1:
            return []
        violation = gds.Violation()
        violation.kind, violation.message, violation.actions = 'fixture', 'Нужен старт во втором слоте', [0]
        return [violation]
    problem.set_schedule_validator(validate, 'g06-fixture-1')
    compiled = problem.compile()
    first = next(i for i,p in enumerate(compiled.domains[0]) if p.start == 0)
    rejected = compiled.evaluate([first])
    repaired = gds.min_conflicts(compiled, [first], options())
    return {'supported': True, 'rejected': schedule(rejected), 'repaired': schedule(repaired),
            'start_slot': repaired.placements[0].start, 'callback_calls': calls}


def placement_suitability():
    """G07: предпочтение начала для действия из двух слотов, без усреднения."""
    problem, action = single_action(horizon=4)
    if not hasattr(problem, 'add_placement_suitability'):
        return {'supported': False}
    mode = action.modes[0]
    mode.duration = 2.
    action.modes = [mode]
    problem.add_action(action)
    problem.add_placement_suitability(0, lambda placement: 1. / (1. + abs(placement.start - 2)))
    compiled = problem.compile()
    return {'supported': True, 'placements': [
        {'start': p.start, 'duration': p.duration, 'negative_log_suitability': compiled.evaluate([i]).objectives[3]}
        for i, p in enumerate(compiled.domains[0])], 'best_start_expected': 2}


def duration_context():
    """G08: сертификат первого действия зависит от размещения на соседней линии."""
    if not hasattr(gds.Problem, 'set_duration_context_provider'):
        return {'supported': False, 'reason': 'DurationRequest/cache не содержат контекст соседних линий'}
    problem = gds.Problem(2)
    for index in range(2):
        resource = gds.Resource()
        resource.name, resource.sequence, resource.initial_state = f'line-{index}', False, [0.]
        problem.add_resource(resource)
        action, mode = gds.Action(), gds.Mode()
        action.name, mode.resource, mode.duration = f'action-{index}', index, 1.
        action.modes = [mode]
        if index == 0:
            action.windows = [gds.Window(0, 1)]
        problem.add_action(action)
    calls = []
    def duration(request):
        calls.append({'action': request.after, 'context': list(request.context), 'version': request.context_version})
        answer = gds.DurationResult()
        answer.seconds = 1.
        reject = request.after == 0 and request.context_version and request.context == [0.]
        answer.status = gds.DurationStatus.INFEASIBLE if reject else gds.DurationStatus.FEASIBLE
        return answer
    problem.set_duration_provider(duration, 'g08-duration')
    problem.set_duration_context_provider(lambda placements: [float(next(p.start for p in placements if p.action == 1))], 'g08-context')
    compiled = problem.compile()
    keys = [next(i for i, p in enumerate(compiled.domains[1]) if p.start == start) for start in (0, 1)]
    rejected, accepted = compiled.evaluate([0, keys[0]]), compiled.evaluate([0, keys[1]])
    count = len(calls)
    replay = compiled.evaluate([0, keys[1]])
    return {'supported': True, 'rejected': schedule(rejected), 'accepted': schedule(accepted),
            'replay_feasible': replay.feasible, 'replay_used_cache': len(calls) == count, 'requests': calls}


def network_weights():
    """G09: предпочтение пересчитывается внутри native solver по binary state."""
    if not hasattr(gds.Problem, 'set_network_weight_provider'):
        return {'supported': False, 'reason': 'Нет callback динамических весов'}
    problem, action = single_action(horizon=2)
    problem.add_action(action)
    states = []
    def provider(domains, state):
        states.append(state)
        value = gds.NetworkWeights()
        value.biases = [-2., 2.]
        return value
    problem.set_network_weight_provider(provider, 'g09-literal-1')
    configuration = options(restarts=1)
    configuration.iterations = 1
    result = gds.solve_gds(problem.compile(), configuration)
    return {'supported': True, 'schedule': schedule(result), 'states': states,
            'start_slot': result.placements[0].start}


CASES = {"exhaustion": exhaustion, "early_success": early_success, "empty_domain": empty_domain,
         "callback_exception": callback_exception, "unit_scaling": unit_scaling, "schedule_validator": schedule_validator,
         "placement_suitability": placement_suitability, "duration_context": duration_context,
         "network_weights": network_weights}


def main():
    """JSON для приложения к issue; пути и версия помогают исключить чужой импорт."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["all", *CASES], default="all")
    args = parser.parse_args()
    core = Path(gds._core.__file__)
    result = {"schema": "gds-upstream-reproduction-1.0", "package_version": version("asc-gds"),
              "python": platform.python_version(), "platform": platform.platform(),
              "gds_file": gds.__file__, "native_file": str(core),
              "native_sha256": hashlib.sha256(core.read_bytes()).hexdigest(),
              "cases": {name: run() for name, run in CASES.items() if args.case in ("all", name)}}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
