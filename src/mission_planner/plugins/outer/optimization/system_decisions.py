"""Перевод численного предложения любого L1 в параметры исходного опыта."""

from typing import ClassVar

from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_design import DESIGN_KEY, DESIGN_SCENARIO, quantized_value


class SystemParameter:
    """Штатный DecisionCodec меняет values; подготавливает модели общий evaluator."""

    IMPLEMENTATION_FILES: ClassVar = {"declaration": "../../experiment/system_design.py"}

    def validate(self, intent, variables):
        selected = [spec for spec in variables if spec.get("kind") == "system_parameter"]
        if not selected:
            return
        if intent.scenario.scenario != DESIGN_SCENARIO:
            raise PlannerError("SYSTEM_DESIGN_INVALID", "Переменная относится к поиску по общему составу")
        definitions = {row["name"]: row for row in intent.scenario.config[DESIGN_KEY]["variables"]}
        for spec in selected:
            if (
                spec.get("name") not in definitions
                or spec.get("bounds") != definitions[spec["name"]]["bounds"]
            ):
                raise PlannerError("SYSTEM_DESIGN_INVALID", "Переменная не совпадает с объявленным поиском")

    def apply(self, intent, spec, value):
        definition = next(
            row for row in intent.scenario.config[DESIGN_KEY]["variables"] if row["name"] == spec["name"]
        )
        intent.scenario.config[DESIGN_KEY]["values"][spec["name"]] = quantized_value(definition, value)

    def repaired(self, spec, evaluation, requested):
        try:
            return float(evaluation.provenance[DESIGN_KEY]["values"][spec["name"]])
        except (KeyError, TypeError) as error:
            raise PlannerError(
                "REPAIRED_DECISION_MISSING", "Оценка не сохранила использованные параметры опыта"
            ) from error
