"""Учебные входы штатной поставки; все параметры примеров задаются здесь."""

from functools import partial
from mission_planner.app.extensions import ExampleTemplate
from mission_planner.scenarios import demo

SCENARIO_LABELS = {"antennaarray": "Антенная сеть", "spacecraft": "Космический аппарат",
                   "svlbi": "Космическая РСДБ", "training": "Обучение планировщика"}


def templates():
    return {name: ExampleTemplate(title=label,
        factory=partial(demo, name),
        instruction="Открыта конфигурация датасета. Проверьте семейства задач и бюджеты, затем соберите датасет." if name == "training" else
                    "Открыта учебная конфигурация. Проверьте параметры, затем запустите построение расписания.",
        default=name == "antennaarray") for name, label in SCENARIO_LABELS.items()}
