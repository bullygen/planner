"""Общий контекст GDS: два действия/ресурса, три слота; без физического расчёта."""

import math

import gds
import pytest


def problem_fixture():
    problem = gds.Problem(3)
    for index in range(2):
        resource = gds.Resource()
        resource.name, resource.sequence, resource.initial_state = f'line-{index}', index == 0, [0.]
        problem.add_resource(resource)
        mode, action = gds.Mode(), gds.Action()
        mode.resource, mode.duration = index, 1.
        action.name, action.modes = f'job-{index}', [mode]
        if index == 0:
            action.windows = [gds.Window(0, 1)]
        problem.add_action(action)
    return problem


def answer(seconds, valid=True):
    value = gds.DurationResult()
    value.seconds = seconds
    value.status = gds.DurationStatus.FEASIBLE if valid else gds.DurationStatus.INFEASIBLE
    return value


def assignment(compiled, second_start):
    return [next(i for i, p in enumerate(domain) if p.start == start)
            for domain, start in zip(compiled.domains, (0, second_start))]


@pytest.mark.parametrize('phase', ['operation', 'transition', 'exact_transition'])
def test_neighbor_placement_changes_certificate_and_cache_key(phase):
    problem = problem_fixture()
    seen, contexts = [], []
    def context(placements):
        result = [float(next(p.start for p in placements if p.action == 1))]
        contexts.append(result)
        return result
    def operation(request):
        seen.append(('operation', request.after, request.context_version, list(request.context)))
        return answer(1., not (phase == 'operation' and request.after == 0 and request.context_version and request.context == [0.]))
    def transition(request):
        seen.append(('transition', request.after, request.context_version, list(request.context)))
        return answer(0., request.context != [0.])
    problem.set_duration_provider(operation, 'fixture-duration-1')
    problem.set_duration_context_provider(context, 'fixture-full-placement-1')
    if phase != 'operation':
        problem.set_transition_provider(transition, 'fixture-transition-1', True)
    if phase == 'exact_transition':
        problem.set_exact_transition_provider(transition, 'fixture-exact-1')
    compiled = problem.compile()
    assert contexts == []
    assert all(not version and not values for _, _, version, values in seen)
    first = compiled.evaluate(assignment(compiled, 0), exact=phase == 'exact_transition')
    second = compiled.evaluate(assignment(compiled, 1), exact=phase == 'exact_transition')
    assert not first.feasible and second.feasible
    assert any(row[1:] == (0, 'fixture-full-placement-1', [0.]) for row in seen)
    assert any(row[1:] == (0, 'fixture-full-placement-1', [1.]) for row in seen)
    count = len(seen)
    assert not compiled.evaluate(assignment(compiled, 0), exact=phase == 'exact_transition').feasible
    assert compiled.evaluate(assignment(compiled, 1), exact=phase == 'exact_transition').feasible
    assert len(seen) == count  # Оба правильных сертификата переиспользованы.
    assert len(contexts) == 4  # Контекст вычисляется и при попадании в duration cache.


def test_empty_context_still_separates_compile_from_evaluate_and_partial_assignments():
    problem = problem_fixture()
    snapshots, requests = [], []
    def context(placements):
        snapshots.append([(p.action, p.start, p.omitted) for p in placements])
        return []
    def duration(request):
        requests.append(request.context_version)
        return answer(1.)
    problem.set_duration_provider(duration, 'fixture')
    problem.set_duration_context_provider(context, 'empty-context-v1')
    compiled = problem.compile()
    assert set(requests) == {''} and not snapshots
    assert compiled.evaluate(assignment(compiled, 1)).feasible
    assert 'empty-context-v1' in requests
    partial = compiled.evaluate([-1, assignment(compiled, 1)[1]])
    assert not partial.feasible and snapshots[-1] == [(1, 1, False)]


@pytest.mark.parametrize('bad', [math.nan, math.inf, -math.inf])
def test_context_nonfinite_values_fail_before_duration_calls(bad):
    problem = problem_fixture()
    calls = []
    def duration(request):
        calls.append(request.context_version)
        return answer(1.)
    problem.set_duration_provider(duration, 'fixture')
    problem.set_duration_context_provider(lambda placements: [bad], 'invalid-context')
    compiled = problem.compile()
    count = len(calls)
    with pytest.raises(ValueError, match='конечным'):
        compiled.evaluate(assignment(compiled, 1))
    assert len(calls) == count


def test_context_exception_does_not_publish_a_stale_certificate():
    problem = problem_fixture()
    fail = False
    def context(placements):
        if fail:
            raise RuntimeError('fixture context unavailable')
        return [1.]
    problem.set_duration_context_provider(context, 'fixture')
    problem.set_duration_provider(lambda request: answer(1.), 'fixture')
    compiled = problem.compile()
    assert compiled.evaluate(assignment(compiled, 1)).feasible
    fail = True
    with pytest.raises(RuntimeError, match='context unavailable'):
        compiled.evaluate(assignment(compiled, 1))
