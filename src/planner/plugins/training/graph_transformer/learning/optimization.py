"""Training §§27,47: исполняемые настройки optimizer, batch и весов losses.

Веса относятся к ошибкам обучения отдельных выходов, а не к научному reward.
Алгоритмы оптимизации предоставляет PyTorch; здесь только проверка параметров
и накопление градиентов переменных по размеру записей без списка их graphs.
"""

import json
from collections import Counter
from copy import deepcopy

from planner.errors import PlannerError
from planner.ports.schema import finite_number


def _error(message, **details):
    """Вернуть пользователю ошибку настройки до выделения модели."""
    raise PlannerError('TRAINING_CONFIG_INVALID', message, **details)


def _number(value, name, *, positive=False):
    """Числовые настройки не принимают boolean и нечисловые JSON значения."""
    if not finite_number(value) or (value <= 0 if positive else value < 0):
        _error('Нужно конечное положительное число' if positive else 'Нужно конечное неотрицательное число', field=name)
    return value


def loss_weight(configuration, group, head=None):
    """Неуказанный коэффициент равен 1; нулевой полностью исключает компоненту."""
    weights = configuration.get('loss_weights', {})
    return weights.get('policy', 1.) if group == 'policy' else weights.get(group, {}).get(head, 1.)


def training_schedule(configuration, stage_names):
    """Проверить исполнимый префикс supervised стадий и целочисленные бюджеты.

    Строки, boolean и дробные epochs не преобразуются молча через int:
    неправильный JSON должен завершиться до создания сети/optimizer.
    """
    stages = configuration.get('stages')
    if (not isinstance(stages, list) or not stages or len(stages) > len(stage_names)
            or any(not isinstance(stage, dict) or set(stage) != {'name', 'epochs'} for stage in stages)
            or [stage['name'] for stage in stages] != list(stage_names[:len(stages)])):
        raise PlannerError('TRAINING_STAGE_ORDER', 'Нужен последовательный префикс imitation, value, ranking с name/epochs')
    if any(type(stage['epochs']) is not int or not 1 <= stage['epochs'] <= 10000 for stage in stages):
        raise PlannerError('TRAINING_BUDGET', 'epochs — целое число от 1 до 10000')
    limits = {}
    for name, upper in [('max_training_steps', None), ('max_validation_steps', None),
                        ('shuffle_buffer', 100000), ('cpu_threads', 256), ('max_parameters', None)]:
        value = configuration.get(name)
        if type(value) is not int or value < 1 or (upper is not None and value > upper):
            raise PlannerError('TRAINING_BUDGET', 'Нужен положительный целочисленный бюджет', field=name, maximum=upper)
        limits[name] = value
    if type(configuration.get('seed')) is not int or type(configuration.get('deterministic', True)) is not bool:
        _error('seed должен быть integer; deterministic должен быть boolean')
    return stages, limits


def optimization_configuration(configuration, heads):
    """Зафиксировать defaults в TrainingRun до выделения модели/optimizer state."""
    try:
        json.dumps(configuration, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError('TRAINING_CONFIG_INVALID', 'Конфигурация должна быть конечным JSON') from error
    if not isinstance(configuration, dict):
        _error('Конфигурация обучения должна быть JSON объектом')
    if not isinstance(heads, list) or any(not isinstance(head, str) or not head for head in heads) or len(heads) != len(set(heads)):
        _error('regression_heads — список уникальных непустых имён')
    if 'profile' in configuration:
        if configuration['profile'] != 'small-cpu':
            _error('Выберите известную конфигурацию сети', field='profile')
        # Materialize the complete configuration in the training record, including explicit overrides.
        defaults = {
            'device': 'cpu', 'cpu_threads': 1, 'batch_size': 1, 'deterministic': True,
            'stages': [{'name': 'gds_imitation_pretrain', 'epochs': 1}, {'name': 'simulator_value_training', 'epochs': 1}],
            'architecture': {'hidden_size': 64, 'layers': 2, 'attention_heads': 4, 'feedforward_size': 128, 'dropout': 0.},
            'max_parameters': 500000, 'shuffle_buffer': 8, 'learning_rate': .001, 'weight_decay': .01,
            'gradient_clip_norm': 1.,
        }
        configuration = defaults | {key: value for key, value in configuration.items() if key != 'profile'}
    allowed = {'seed', 'stages', 'architecture', 'device', 'cpu_threads', 'max_parameters',
        'max_training_steps', 'max_validation_steps', 'shuffle_buffer', 'learning_rate', 'weight_decay',
        'gradient_clip_norm', 'deterministic', 'regression_heads', 'episode_budget', 'continuous_loss_weight',
        'batch_size', 'optimizer', 'loss_weights'}
    if set(configuration) - allowed:
        _error('Неизвестные параметры обучения', fields=sorted(set(configuration) - allowed))
    result = deepcopy(configuration)
    for name in ('learning_rate', 'gradient_clip_norm'):
        _number(result.get(name), name, positive=True)
    _number(result.get('weight_decay'), 'weight_decay')
    _number(result.get('continuous_loss_weight', 0.), 'continuous_loss_weight')
    batch = result.setdefault('batch_size', 1)
    if type(batch) is not int or batch < 1:
        _error('batch_size — положительное целое число эпизодов/пар')
    optimizer = result.get('optimizer', {'name': 'adamw'})
    if (not isinstance(optimizer, dict) or not isinstance(optimizer.get('name'), str)
            or optimizer['name'] not in {'adamw', 'sgd'}):
        _error('optimizer.name должен быть adamw или sgd')
    defaults = ({'name': 'adamw', 'betas': [.9, .999], 'eps': 1e-8, 'amsgrad': False, 'foreach': False}
                if optimizer['name'] == 'adamw' else
                {'name': 'sgd', 'momentum': 0., 'dampening': 0., 'nesterov': False, 'foreach': False})
    if set(optimizer) - set(defaults):
        _error('Неподдерживаемые параметры выбранного optimizer', fields=sorted(set(optimizer) - set(defaults)))
    optimizer = {**defaults, **optimizer}
    for flag in ('foreach', 'amsgrad' if optimizer['name'] == 'adamw' else 'nesterov'):
        if type(optimizer[flag]) is not bool:
            _error('Флаг optimizer должен быть boolean', field=flag)
    if optimizer['name'] == 'adamw':
        betas = optimizer['betas']
        if not isinstance(betas, list) or len(betas) != 2:
            _error('betas содержит два коэффициента в [0,1)')
        for beta in betas:
            if _number(beta, 'optimizer.betas') >= 1:
                _error('betas содержит два коэффициента в [0,1)')
        _number(optimizer['eps'], 'optimizer.eps', positive=True)
    else:
        for name in ('momentum', 'dampening'):
            _number(optimizer[name], 'optimizer.' + name)
        if optimizer['nesterov'] and (optimizer['momentum'] <= 0 or optimizer['dampening'] != 0):
            _error('Nesterov требует momentum > 0 и dampening = 0')
    result['optimizer'] = optimizer
    weights = result.get('loss_weights', {})
    if not isinstance(weights, dict) or set(weights) - {'policy', 'outcome', 'ranking'}:
        _error('loss_weights содержит policy, outcome и ranking')
    resolved = {'policy': _number(weights.get('policy', 1.), 'loss_weights.policy')}
    for group, names in (('outcome', ['p_structural_feasible', 'p_simulation_success', *heads]), ('ranking', heads)):
        selected = weights.get(group, {})
        if not isinstance(selected, dict) or set(selected) - set(names):
            _error('Вес указан для неизвестной/невыбранной головы', group=group)
        resolved[group] = {name: _number(selected.get(name, 1.), f'loss_weights.{group}.{name}') for name in names}
    result['loss_weights'] = resolved
    return result


def make_optimizer(model, configuration):
    """Только установленные алгоритмы PyTorch; JSON не выбирает импорт кода."""
    import torch
    options = dict(configuration['optimizer'])
    name = options.pop('name')
    if name == 'adamw':
        options['betas'] = tuple(options['betas'])
        cls = torch.optim.AdamW
    elif name == 'sgd':
        cls = torch.optim.SGD
    else:
        _error('Неподдерживаемый optimizer')
    return cls(model.parameters(), lr=configuration['learning_rate'], weight_decay=configuration['weight_decay'], **options)


class GradientBatch:
    """Средний loss реального пакета; одновременно живут graphs одной записи.

    Каждый backward получает loss/B. Последний неполный пакет корректируется
    множителем B/n до clipping. None-loss эпизоды вообще не входят в n.
    Счётчики использованных labels возвращаются только после успешного step.
    """

    def __init__(self, model, optimizer, *, size, clip_norm, check):
        """Держать только ссылки на параметры и счётчики текущего пакета."""
        self.parameters = list(model.parameters())
        self.optimizer, self.size, self.clip_norm, self.check = optimizer, size, clip_norm, check
        self.pending, self.steps, self.labels = 0, 0, Counter()
        self.optimizer.zero_grad(set_to_none=True)

    def add(self, loss, heads):
        """Освободить graph при backward; не хранить losses/tensors всего batch."""
        (loss / self.size).backward()
        self.pending += 1
        self.labels.update(set(heads))
        return self.flush() if self.pending == self.size else {}

    def flush(self):
        """Обновить один полный/последний пакет; пустой пакет не меняет optimizer."""
        import torch
        if not self.pending:
            return {}
        if self.check is not None:
            self.check()
        factor = self.size / self.pending
        for parameter in self.parameters:
            if parameter.grad is not None:
                parameter.grad.mul_(factor)
        torch.nn.utils.clip_grad_norm_(self.parameters, self.clip_norm, error_if_nonfinite=True)
        self.optimizer.step()
        used = dict(self.labels)
        self.steps += 1
        self.discard()
        return used

    def discard(self):
        """Отмена/ошибка не переносит неполный пакет в следующий запуск."""
        self.optimizer.zero_grad(set_to_none=True)
        self.pending = 0
        self.labels.clear()
