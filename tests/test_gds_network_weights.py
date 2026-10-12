"""Динамическая W: буквальные 1–2 действия/слота, без физических сценариев."""

import math

import gds
import pytest


def problem(count=1):
    """Каждое искусственное действие имеет собственный ресурс и два размещения."""
    value = gds.Problem(2)
    for index in range(count):
        resource = gds.Resource()
        resource.name = f'fixture-{index}'
        value.add_resource(resource)
        action, mode = gds.Action(), gds.Mode()
        action.name, mode.resource, mode.duration = f'action-{index}', index, 1.
        action.modes = [mode]
        value.add_action(action)
    return value


def weights(biases=(), pairs=()):
    """Явно заданные безразмерные поправки; никакой модели прибора."""
    value = gds.NetworkWeights()
    value.biases, value.pairs = list(biases), list(pairs)
    return value


def pair(var_a, val_a, var_b, val_b, weight):
    """Заполнить публичный POD API существующей привязки GDS."""
    value = gds.WeightedPair()
    value.var_a, value.val_a, value.var_b, value.val_b, value.weight = var_a, val_a, var_b, val_b, weight
    return value


def snapshot(net):
    """Наблюдаемое состояние и входы для проверки атомарности плохого обновления."""
    return (net.get_state(), net.get_inputs(), net.get_guard_state(), net.iterations, net.transitions,
            [[net.get_unary_bias(i, j) for j in range(size)] for i, size in enumerate(net.get_domain_sizes())])


def test_native_solver_uses_weights_before_first_step_and_after_flip():
    value, seen = problem(), []

    def provider(compiled, state):
        assert [[p.start for p in row] for row in compiled.domains] == [[0, 1]]
        seen.append(state)
        return weights([-2., 2.])

    value.set_network_weight_provider(provider, 'literal-v1')
    config = gds.SolverOptions()
    config.iterations, config.restarts, config.repair_steps = 1, 1, 1
    result = gds.solve_gds(value.compile(), config)
    assert result.feasible and result.placements[0].start == 1
    assert seen == [[[0, 0]], [[0, 1]]]
    assert result.search_statistics['network_weight_updates'] == 2
    assert result.search_statistics['network_steps'] == 1


def test_remote_slot_change_replaces_conditional_pair_and_bias():
    value, seen = problem(2), []
    value.add_pair_suitability(0, 1, lambda a, b: .5)
    value.add_placement_suitability(0, lambda p: .25)

    def provider(compiled, state):
        seen.append(state)
        # Буквальная функция текущих слотов: смена первого действия меняет
        # связь и смещение второго. Это проверка контракта, не физическая модель.
        correction = 3. if state[0][0] else -2.
        return weights([0., 0., correction, 0.], [pair(0, 0, 1, 0, correction)])

    value.set_network_weight_provider(provider, 'literal-v1')
    compiled = value.compile()
    net = compiled.make_network()
    net.set_assignment([0, 0])
    assert compiled.refresh_network_weights(net)
    assert net.get_weight(0, 0, 1, 0) == pytest.approx(math.tanh(math.log(.5)) + 3.)
    assert net.get_unary_bias(0, 0) == pytest.approx(math.tanh(math.log(.25)))
    net.set_assignment([1, 0])
    compiled.refresh_network_weights(net)
    assert net.get_unary_bias(1, 0) == -2.
    assert net.get_weight(0, 0, 1, 0) == pytest.approx(math.tanh(math.log(.5)) - 2.)
    old = snapshot(net)
    compiled.refresh_network_weights(net)
    assert snapshot(net) == old  # Нет накопления предыдущих динамических поправок.
    assert seen[-1] == [[0, 1], [1, 0]]


def test_ambiguous_binary_rows_are_not_silently_decoded_as_a_physical_plan():
    value, seen = problem(2), []
    value.set_network_weight_provider(lambda domains, state: seen.append(state) or weights(), 'literal-v1')
    compiled = value.compile()
    net = compiled.make_network()
    net.set_state([1, 1, 0, 0])
    compiled.refresh_network_weights(net)
    assert seen == [[[1, 1], [0, 0]]]
    assert net.decode_assignment() == [-1, -1]


def test_atomic_weight_change_keeps_hard_pairs_nogoods_counters_and_rng():
    compiled = problem(2).compile()
    left, right = compiled.make_network(seed=77), compiled.make_network(seed=77)
    for net in (left, right):
        net.add_forbidden_pair(0, 0, 1, 1)
        net.add_nogood([0, 0])
        net.finalize_weights()
        net.set_assignment([0, 0])
        net.step()
    before = snapshot(left)
    left.replace_soft_weights([], [0.] * 4)
    assert snapshot(left) == before
    assert left.get_weight(0, 0, 1, 1) == -left.w_forbidden
    assert [(p.var_a, p.val_a, p.var_b, p.val_b) for p in left.get_forbidden_pairs()] == [(0, 0, 1, 1)]
    for _ in range(4):
        a, b = left.step(), right.step()
        assert (a.variable, a.neuron_index, a.flipped) == (b.variable, b.neuron_index, b.flipped)
        assert snapshot(left) == snapshot(right)
    left.set_assignment([0, 0])
    right.set_assignment([0, 0])
    assert not left.is_satisfied() and snapshot(left) == snapshot(right)


@pytest.mark.parametrize('biases,pairs', [
    ([0.], []), ([0., math.nan], []), ([0., math.inf], []),
    ([0., 0.], [(0, 0, 0, 0, 1.)]), ([0., 0.], [(0, 0, 7, 0, 1.)]),
    ([0., 0.], [(0, 0, 0, 1, math.inf)]), ([0., 0.], [(0, 0, 0, 1, math.nan)]),
])
def test_invalid_updates_leave_previous_network_unchanged(biases, pairs):
    net = problem().compile().make_network()
    net.replace_soft_weights([pair(0, 0, 0, 1, .3)], [.2, .4])
    net.set_assignment([0])
    before, old_weight = snapshot(net), net.get_weight(0, 0, 0, 1)
    with pytest.raises((ValueError, RuntimeError)):
        net.replace_soft_weights([pair(*p) for p in pairs], biases)
    assert snapshot(net) == before and net.get_weight(0, 0, 0, 1) == old_weight


def test_provider_exception_does_not_become_a_successful_plan():
    value = problem()
    def fail(domains, state):
        raise RuntimeError('literal provider failure')
    value.set_network_weight_provider(fail, 'literal-v1')
    with pytest.raises(RuntimeError, match='literal provider failure'):
        gds.solve_gds(value.compile())


def test_provider_rejects_bad_length_without_partial_application():
    value = problem()
    value.set_network_weight_provider(lambda domains, state: weights([1.]), 'literal-v1')
    compiled = value.compile()
    net = compiled.make_network()
    before = snapshot(net)
    with pytest.raises(ValueError, match='число динамических'):
        compiled.refresh_network_weights(net)
    assert snapshot(net) == before


def test_hard_independent_validation_still_rejects_rewarded_candidate():
    value = problem()
    value.set_network_weight_provider(lambda domains, state: weights([-2., 2.]), 'literal-v1')
    def reject(placements):
        violation = gds.Violation()
        violation.kind, violation.message, violation.actions = 'fixture', 'blocked', [0]
        return [violation]
    value.set_schedule_validator(reject, 'blocked-v1')
    config = gds.SolverOptions()
    config.iterations, config.restarts, config.repair_steps = 1, 1, 1
    result = gds.solve_gds(value.compile(), config)
    assert not result.feasible and any(v.kind == 'fixture' for v in result.violations)


def test_provider_not_called_at_compile_or_independent_evaluate():
    value, seen = problem(), []
    value.set_network_weight_provider(lambda domains, state: seen.append(state) or weights(), 'literal-v1')
    compiled = value.compile()
    assert compiled.evaluate([0]).feasible
    assert not seen
    assert not problem().compile().refresh_network_weights(compiled.make_network())


def test_mismatched_domains_and_empty_model_version_rejected():
    value = problem()
    with pytest.raises(ValueError, match='версия'):
        value.set_network_weight_provider(lambda domains, state: weights(), '')
    value.set_network_weight_provider(lambda domains, state: weights(), 'literal-v1')
    with pytest.raises(ValueError, match='domains'):
        value.compile().refresh_network_weights(problem(2).compile().make_network())
