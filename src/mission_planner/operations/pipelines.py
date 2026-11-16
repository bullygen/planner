"""One saved graph for every domain and every installed L1–L5 provider."""

from mission_planner.app.pipelines import run_pipeline, validate_pipeline
from mission_planner.operations.workflow import PlannerOperation


def validate_worker(definition, attributes, context):
    """Validate a saved graph before admission to an ordinary worker."""
    validate_pipeline(context, context.materialize(definition), bindings=attributes.get('bindings'))


def validate_trainer(definition, attributes, context):
    """The trainer route accepts the same data and explicitly permits training steps."""
    validate_pipeline(context, context.materialize(definition), bindings=attributes.get('bindings'),
                      execution_kind='trainer')


class RunPipeline(PlannerOperation):
    """Исполнить сохранённый граф MSB и сохранить исход каждого шага."""

    OPERATION = 'run_pipeline'

    def _run_pipeline_pipelinedefinition(self, obj, attributes):
        return run_pipeline(self.planner, self.planner.materialize(obj), bindings=attributes.get('bindings'))


class RunTrainingPipeline(PlannerOperation):
    """Исполнить тот же граф с правом запуска L5 в очереди trainer."""

    OPERATION = 'run_training_pipeline'

    def _run_training_pipeline_pipelinedefinition(self, obj, attributes):
        return run_pipeline(self.planner, self.planner.materialize(obj), bindings=attributes.get('bindings'),
                            execution_kind='trainer')
