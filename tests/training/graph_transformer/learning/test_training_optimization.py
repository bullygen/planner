"""Training §§27,47: заданные losses/градиенты, без обучения и native задач.

FakeLoss записывает известный scalar gradient; fake optimizer только читает
его. Ни autograd.backward, ни настоящий optimizer.step здесь не вызываются.
"""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
import torch

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.learning import optimization
from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
from mission_planner.scenarios.training import smoke_training_configuration
from mission_planner.storage.local_project_store import digest


def config(**overrides):
    """Малый JSON настроек, без создания сети или учебного набора."""
    return optimization.optimization_configuration({**smoke_training_configuration(), **overrides}, ['cost'])


def test_defaults_are_explicit_independent_and_part_of_resume_identity():
    raw = smoke_training_configuration()
    for key in ('optimizer', 'batch_size', 'loss_weights'):
        raw.pop(key)
    before = deepcopy(raw)
    saved = optimization.optimization_configuration(raw, ['cost'])
    assert raw == before
    assert saved['batch_size'] == 1 and saved['optimizer']['name'] == 'adamw'
    assert saved['optimizer']['foreach'] is False
    assert saved['loss_weights'] == {'policy': 1., 'outcome': {
        'p_structural_feasible': 1., 'p_simulation_success': 1., 'cost': 1.}, 'ranking': {'cost': 1.}}
    assert optimization.optimization_configuration(saved, ['cost']) == saved
    baseline = digest(saved)
    for changed in (config(batch_size=7), config(optimizer={'name': 'sgd', 'momentum': .9}),
                    config(loss_weights={'outcome': {'cost': 2.}}), config(learning_rate=.0002)):
        assert digest(changed) != baseline
    saved['stages'][0]['epochs'] = 42
    assert raw == before


@pytest.mark.parametrize('override', [
    {'batch_size': 0}, {'batch_size': True}, {'batch_size': 1.5},
    {'optimizer': 'adamw'}, {'optimizer': {'name': 'custom_import'}}, {'optimizer': {'name': []}},
    {'optimizer': {'name': 'adamw', 'momentum': .9}},
    {'optimizer': {'name': 'adamw', 'betas': [.9, 1.]}},
    {'optimizer': {'name': 'adamw', 'betas': [.9]}},
    {'optimizer': {'name': 'adamw', 'eps': 0.}},
    {'optimizer': {'name': 'adamw', 'amsgrad': 1}},
    {'optimizer': {'name': 'sgd', 'foreach': None}},
    {'optimizer': {'name': 'sgd', 'nesterov': True}},
    {'optimizer': {'name': 'sgd', 'momentum': .9, 'nesterov': True, 'dampening': .1}},
    {'learning_rate': float('nan')}, {'learning_rate': 0.}, {'weight_decay': -1.},
    {'loss_weights': {'policy': False}}, {'loss_weights': {'outcome': {'missing': 1.}}},
    {'loss_weights': {'ranking': {'p_simulation_success': 1.}}},
    {'loss_weights': {'ranking': {'cost': -1.}}}, {'loss_weights': {'unknown': 1.}},
    {'misspelled_batch_size': 2}])
def test_invalid_configuration_is_rejected_before_model_or_optimizer(override):
    with pytest.raises(PlannerError, match='TRAINING_CONFIG_INVALID'):
        config(**override)


@pytest.mark.parametrize('name', ['adamw', 'sgd'])
def test_factory_passes_explicit_options_to_upstream_without_instantiating_optimizer(monkeypatch, name):
    calls = []
    options = {'name': name, **({'betas': [.8, .99], 'amsgrad': True} if name == 'adamw' else
                               {'momentum': .9, 'nesterov': True})}
    saved = config(optimizer=options, learning_rate=.02, weight_decay=.03)
    model = NS(parameters=lambda: iter(['parameter-reference']))
    def create(parameters, **kwargs):
        calls.append((list(parameters), kwargs))
        return 'fake-optimizer'
    monkeypatch.setattr(torch.optim, 'AdamW' if name == 'adamw' else 'SGD', create)
    assert optimization.make_optimizer(model, saved) == 'fake-optimizer'
    passed = {key: value for key, value in saved['optimizer'].items() if key != 'name'}
    if name == 'adamw': passed['betas'] = tuple(passed['betas'])
    assert calls == [(['parameter-reference'], {'lr': .02, 'weight_decay': .03, **passed})]


class FakeModel:
    """Один scalar для проверки арифметики gradients, не PlannerNetwork."""
    def __init__(self):
        self.parameter = torch.nn.Parameter(torch.tensor(0.))

    def parameters(self):
        return iter([self.parameter])

    def train(self, enabled):
        self.training = enabled


class FakeOptimizer:
    """Обновления весов запрещены; записываются только подготовленные gradients."""
    def __init__(self, model):
        self.model, self.gradients = model, []

    def zero_grad(self, *, set_to_none):
        assert set_to_none
        self.model.parameter.grad = None

    def step(self):
        self.gradients.append(float(self.model.parameter.grad))
        assert float(self.model.parameter.detach()) == 0.


class FakeLoss:
    """Задать производную вручную; граф вычислений отсутствует."""
    def __init__(self, parameter, gradient):
        self.parameter, self.gradient = parameter, gradient

    def __truediv__(self, denominator):
        return FakeLoss(self.parameter, self.gradient / denominator)

    def backward(self):
        value = torch.tensor(self.gradient)
        if self.parameter.grad is None: self.parameter.grad = value
        else: self.parameter.grad.add_(value)


def test_batches_average_actual_count_then_clip_and_count_only_successful_labels():
    model = FakeModel(); optimizer = FakeOptimizer(model)
    checks = []
    batch = optimization.GradientBatch(model, optimizer, size=2, clip_norm=8., check=lambda: checks.append(True))
    assert batch.add(FakeLoss(model.parameter, 2.), ['cost', 'cost']) == {}
    assert optimizer.gradients == []
    assert batch.add(FakeLoss(model.parameter, 6.), ['cost', 'policy']) == {'cost': 2, 'policy': 1}
    assert optimizer.gradients == pytest.approx([4.])
    assert batch.add(FakeLoss(model.parameter, 10.), ['cost']) == {}
    assert batch.flush() == {'cost': 1}
    assert optimizer.gradients == pytest.approx([4., 8.])
    assert batch.flush() == {} and len(checks) == 2 and batch.steps == 2
    assert model.parameter.grad is None and batch.pending == 0 and not batch.labels


@pytest.mark.parametrize('failure', ['cancel', 'step', 'nonfinite'])
def test_failed_batch_is_discarded_without_used_labels(failure):
    model = FakeModel(); optimizer = FakeOptimizer(model)
    def check():
        if failure == 'cancel': raise RuntimeError('cancel')
    def fail():
        raise RuntimeError('step')
    if failure == 'step': optimizer.step = fail
    batch = optimization.GradientBatch(model, optimizer, size=2, clip_norm=8., check=check)
    batch.add(FakeLoss(model.parameter, float('nan') if failure == 'nonfinite' else 2.), ['cost'])
    with pytest.raises(RuntimeError):
        try: batch.flush()
        finally: batch.discard()
    assert batch.steps == 0 and batch.pending == 0 and not batch.labels
    assert optimizer.gradients == [] and model.parameter.grad is None


@pytest.mark.parametrize('split,limit,expected', [('train', 3, [4., 10.]), ('train', 1, [2.]),
                                               ('validation', 3, [])])
def test_epoch_wires_stream_limits_partial_batch_and_usage_without_autograd(monkeypatch, split, limit, expected):
    from mission_planner.plugins.training.graph_transformer.data import partitions
    rows = [None, 2., 6., 10., 100.]
    monkeypatch.setattr(partitions, 'training_rows', lambda *args, **kwargs: iter(rows))
    monkeypatch.setattr(learning, 'shuffled_records', lambda records, *args: records)
    monkeypatch.setattr(learning, 'control_progress', lambda *args, **kwargs: None)
    seen = []
    def loss(_, model, manifest, row, configuration, device):
        seen.append(row)
        return (None, {}) if row is None else (torch.tensor(row), {'literal': row, '_label_heads': ['cost']})
    monkeypatch.setattr(learning, 'pair_loss', loss)
    class ArithmeticBatch(optimization.GradientBatch):
        def add(self, loss, heads):
            assert not loss.requires_grad
            return super().add(FakeLoss(self.parameters[0], float(loss)), heads)
    monkeypatch.setattr(learning, 'GradientBatch', ArithmeticBatch)
    model = FakeModel(); optimizer = FakeOptimizer(model)
    result = learning.run_epoch(NS(control=None), model, optimizer, None, {},
        config(batch_size=2, gradient_clip_norm=100.),
        {'shuffle_buffer': 1, 'max_training_steps': limit, 'max_validation_steps': limit},
        stage=learning.STAGES[2], split=split, epoch=1, seed=42, device='cpu')
    assert seen == rows[:limit+1] and optimizer.gradients == pytest.approx(expected)
    assert result['samples'] == limit and result['optimizer_steps'] == len(expected)
    assert result['label_counts'] == {'cost': limit} and result['batch_size'] == 2
    assert result['loss'] == result['heads']['literal'] == sum(rows[1:limit+1])/limit
    assert model.training is (split == 'train') and model.parameter.grad is None


def test_disabled_policy_is_rejected_before_loading_graph_or_model():
    from mission_planner.plugins.training.graph_transformer.inference.engine import decode_proposals
    bundle = NS(contract={'head_label_sources': {'policy': {'trained': False}}})
    with pytest.raises(PlannerError, match='MODEL_HEAD_UNTRAINED'):
        decode_proposals(None, bundle, None, None, {})


@pytest.mark.parametrize('failure', ['nonfinite', 'cancel', 'empty'])
def test_epoch_failure_cleans_pending_gradient_and_does_not_step(monkeypatch, failure):
    from mission_planner.plugins.training.graph_transformer.data import partitions
    monkeypatch.setattr(partitions, 'training_rows', lambda *args, **kwargs: iter([0, 1]))
    monkeypatch.setattr(learning, 'shuffled_records', lambda records, *args: records)
    monkeypatch.setattr(learning, 'control_progress', lambda *args, **kwargs: None)
    def loss(_, model, manifest, row, configuration, device):
        if failure == 'empty': return None, {}
        if row == 1 and failure == 'cancel': raise PlannerError('RUN_CANCELLED', 'Fixture cancel')
        return torch.tensor(float('nan') if row else 2.), {'_label_heads': ['cost']}
    monkeypatch.setattr(learning, 'pair_loss', loss)
    batches = []
    class ArithmeticBatch(optimization.GradientBatch):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs); batches.append(self)

        def add(self, loss, heads):
            return super().add(FakeLoss(self.parameters[0], float(loss)), heads)
    monkeypatch.setattr(learning, 'GradientBatch', ArithmeticBatch)
    model = FakeModel(); optimizer = FakeOptimizer(model)
    code = {'nonfinite': 'TRAINING_NONFINITE', 'cancel': 'RUN_CANCELLED', 'empty': 'TRAINING_LABELS_EMPTY'}[failure]
    with pytest.raises(PlannerError, match=code):
        learning.run_epoch(NS(control=None), model, optimizer, None, {}, config(batch_size=2),
            {'shuffle_buffer': 1, 'max_training_steps': 3}, stage=learning.STAGES[2],
            split='train', epoch=1, seed=42, device='cpu')
    assert optimizer.gradients == [] and model.parameter.grad is None
    assert len(batches) == 1 and batches[0].pending == batches[0].steps == 0 and not batches[0].labels


def test_ui_help_covers_editable_settings_for_request_and_saved_configuration():
    from mission_planner.domain.configuration_help import configuration_help
    rows = configuration_help()['entries']
    for owner, prefix in [('operation:train', ['configuration']), ('TrainingRun', ['config'])]:
        fields = {'.'.join(row['path'][len(prefix):]): row for row in rows
                  if row['owner'] == owner and row['path'][:len(prefix)] == prefix}
        for path in ('batch_size', 'learning_rate', 'weight_decay', 'loss_weights.policy',
                     'loss_weights.outcome.*', 'loss_weights.ranking.*', 'optimizer.name',
                     'optimizer.betas', 'optimizer.eps', 'optimizer.amsgrad', 'optimizer.foreach',
                     'optimizer.momentum', 'optimizer.dampening', 'optimizer.nesterov'):
            assert fields[path]['description']
        assert fields['max_training_steps']['unit'] == 'записи/эпоха'
