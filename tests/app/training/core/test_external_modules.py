"""Контракт внешнего L5: файлы, возобновление и независимая физическая проверка.

JSON-счётчик здесь проверяет передачу состояния, а не качество обучения.
Реальная архитектура проверяется отдельно в учебном внешнем пакете.
"""
import json
from planner.errors import PlannerError


def train(source, context):
    filename = context.directory / 'weights.json'
    step = json.loads(context.files['weights.json'].read_text())['steps'] if context.files else 0
    assert step == context.steps
    start = step + 1
    for step in range(start, context.parameters['steps'] + 1):
        context.check()
        filename.write_text(json.dumps({'steps': step, 'exposure_s': 20.}))
        context.checkpoint({'weights.json': filename}, metadata={'architecture': 'contract-test'}, steps=step)
        if getattr(context.planner.control, 'stop_after', None) == step:
            context.planner.control.stopped = True
    context.check()
    return context.model({'weights.json': filename}, metadata={'architecture': 'contract-test'}, steps=step)


def predict(source, context):
    result = source.clone()
    result.goals.get_items()[0].duration_s = json.loads(context.files['weights.json'].read_text())['exposure_s']
    return result


PARAMETERS = {'type': 'object', 'properties': {'steps': {'type': 'integer', 'minimum': 1, 'default': 3}},
              'additionalProperties': False}


class Stop:
    stop_after = 1
    stopped = False

    def check(self):
        if self.stopped:
            raise PlannerError('JOB_CANCELLED', 'Contract cancellation')

__test__ = False
