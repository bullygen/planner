"""L2 learned engine для установленных учебных адаптеров.

Сценарные feature/mask/baseline задаёт адаптер training. Torch загружается
при явном выборе этого engine, классический solver остаётся fallback и repair.
"""

from planner.runtime.engines.implementation import engine_spec
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.environment.runtime import (
    runtime_scheduler,
    supported_scenarios,
)


class LearnedScheduler:
    """Project-scoped выбор immutable ModelRegistryEntry по имени, без dynamic code."""

    IMPLEMENTATION_FILES = {'block_decisions': '../../../domain/block_decisions.py',
                            'schema_validation': '../../../ports/schema.py',
                            'block_moves': '../../../domain/plans/__init__.py',
                            'runtime': '../../training/graph_transformer/environment/runtime.py', 'teachers': '../../training/graph_transformer/environment/teachers.py',
                            'inference': '../../training/graph_transformer/inference/engine.py',
                            'request_contract': '../../training/graph_transformer/inference/request_contract.py',
                            'graph_size_ood': '../../training/graph_transformer/inference/graph_size_ood.py',
                            'inference_context': '../../training/graph_transformer/inference/inference_context.py',
                            'inference_request': '../../training/graph_transformer/inference/inference_request.py',
                            'inference_request_schema': '../../training/graph_transformer/inference/schemas/planner-inference-request-1.0.json',
                            'inference_response_schema': '../../training/graph_transformer/inference/schemas/planner-inference-response-1.0.json',
                            'model_contract': '../../training/graph_transformer/model/contracts.py',
                            'model_contract_schema': '../../training/graph_transformer/model/schemas/model-contract-1.0.json'}

    def __init__(self, context):
        from planner.ports.execution.context import engine_context
        self.context = engine_context(context)
        self.spec = engine_spec(type(self), "scheduler", "learned", repair=True, external_masks=True,
                                scenarios=supported_scenarios(self.context), baseline_fallback=True, final_physics_external=True)

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Модель предложений не удостоверяет себя; проверяет классический L2."""
        return runtime_scheduler(self.context, schedule.scenario, twin=twin).check(schedule, twin=twin,
            revalidate_block_configuration=revalidate_block_configuration, dynamics=dynamics)

    def plan(self, intent):
        """Одна строка profile.scheduler выбирает engine, контракт сценария тот же."""
        configuration = intent.scenario.config.get("learned_scheduler")
        if not configuration:
            raise PlannerError("MODEL_CONFIG_REQUIRED", "Для learned scheduler укажите model_entry и search configuration")
        return self.propose(intent, configuration["model_entry"], configuration["search"])

    def propose(self, intent, entry_name, configuration):
        """Явный вызов из операции/benchmark использует тот же implementation."""
        from planner.domain.block_decisions import prepare_block_candidate
        intent, rejected = prepare_block_candidate(intent)
        if rejected is not None:
            return rejected
        from planner.domain import ModelRegistryEntry
        from planner.plugins.training.graph_transformer.inference.engine import infer_schedule
        entry = self.context.project.get_item(entry_name)
        if not isinstance(entry, ModelRegistryEntry):
            raise PlannerError("MODEL_ENTRY_REQUIRED", "Выбранный объект не является записью model registry")
        return infer_schedule(self.context, entry, intent, configuration)

    def repair(self, schedule, feedback):
        """Feedback исправляет классический solver выбранного учебного адаптера."""
        return runtime_scheduler(self.context, schedule.scenario).repair(schedule, feedback)
