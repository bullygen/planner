"""Reuse evaluations in L1 search and preserve the optimizer's random sequence."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import random

import numpy as np

from planner.domain import PlanEvaluation
from planner.domain.mission.objectives import checked_evaluation, objective_units
from planner.errors import PlannerError
from planner.runtime.provenance import evaluation_input_manifest, software_manifest
from planner.storage.local_project_store import atomic_json, digest, safe_path


@contextmanager
def preserve_random_state():
    """pymoo uses global generators. External callbacks must not change its sequence."""
    numpy_state, python_state = np.random.get_state(), random.getstate()
    try:
        yield
    finally:
        np.random.set_state(numpy_state)
        random.setstate(python_state)


class EvaluationCache:
    """Каждая полная оценка хранится отдельно; ключ учитывает seeds, sources, engines."""

    def __init__(self, root, *, versions=None, input_provider=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.versions = software_manifest() if versions is None else deepcopy(versions)
        self.input_provider = input_provider or evaluation_input_manifest

    @classmethod
    def for_planner(cls, planner):
        """Общий набор физических опытов EDA и L1 внутри одного каталога запуска."""
        from planner.ports.execution.context import engine_context
        context = engine_context(planner)
        if context.run_directory is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Укажите каталог запуска для сохранения опытов")
        versions = {"software": context.software_manifest(), "project": context.project_id}
        return cls(context.run_directory / "evaluations", versions=versions, input_provider=context.evaluation_inputs)

    def read(self, key, scenario):
        """Check the stored evaluation before reuse or inclusion in the final front."""
        path = safe_path(self.root, f"{key}.json")
        try:
            payload = json.loads(path.read_bytes())
            evaluation = payload["evaluation"]
            checksum = payload["sha256"]
        except (KeyError, TypeError, ValueError, FileNotFoundError) as error:
            raise PlannerError("CACHE_CORRUPTED", "Не удалось прочитать сохранённую оценку") from error
        if digest(evaluation) != checksum:
            raise PlannerError("CACHE_CORRUPTED", "Повреждена сохранённая оценка")
        return checked_evaluation(PlanEvaluation.from_dict(evaluation), scenario)

    def evaluate(self, intent, evaluator):
        """Повторный кандидат не запускает SOAP или синтез, если версии идентичны."""
        objective_units(intent.scenario)
        provider = getattr(evaluator, 'evaluation_inputs', self.input_provider)
        inputs = provider(intent)
        if 'evaluation_inputs' in self.versions and self.versions['evaluation_inputs'] != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оптимизации')
        key = digest({"intent": intent.to_dict(), "versions": self.versions, "inputs": inputs})
        path = self.root / f"{key}.json"
        if path.exists():
            return self.read(key, intent.scenario), key
        with preserve_random_state():
            result = evaluator(intent)
        result = checked_evaluation(result, intent.scenario)
        if provider(intent) != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оценки')
        value = result.to_dict()
        atomic_json(path, {"evaluation": value, "sha256": digest(value)})
        return result, key
