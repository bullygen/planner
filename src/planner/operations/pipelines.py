"""One saved graph for every domain and every installed L1–L5 provider."""

from planner.workflow import run_pipeline, validate_pipeline
from planner.operations.workflow import PlannerOperation


def validate_worker(definition, attributes, context):
    """Validate a saved graph before admission to an ordinary worker."""
    validate_pipeline(context, context.materialize(definition), bindings=attributes.get('bindings'))


def validate_trainer(definition, attributes, context):
    """The trainer route accepts the same data and explicitly permits training steps."""
    validate_pipeline(context, context.materialize(definition), bindings=attributes.get('bindings'),
                      execution_kind='trainer')


class Pipelines(PlannerOperation):
    VERBS = {
        'run_task': 'Вызвать зарегистрированный шаг для проверенного входа MSB.',
        'run_pipeline': 'Исполнить сохранённый граф MSB и сохранить исход каждого шага.',
        'run_training_pipeline': 'Исполнить тот же граф с правом запуска L5 в очереди trainer.',
    }

    def _run_task(self, obj, attributes):
        """task — имя из установленного реестра; остальные поля — вход шага."""
        task = self.planner.registry.task(attributes['task'])
        return task.run(self.planner, obj, {key: value for key, value in attributes.items() if key != 'task'})

    def _run_pipeline_pipelinedefinition(self, obj, attributes):
        return run_pipeline(self.planner, self.planner.materialize(obj), bindings=attributes.get('bindings'))

    def _run_training_pipeline_pipelinedefinition(self, obj, attributes):
        return run_pipeline(self.planner, self.planner.materialize(obj), bindings=attributes.get('bindings'),
                            execution_kind='trainer')
