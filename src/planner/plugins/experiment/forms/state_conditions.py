"""Сохраняемые условия на реальные скалярные поля моделей участников."""

from planner.plugins.experiment.forms.inputs import approval_field, array, enum_field, kind_variants, number, program_goal_field


def state_condition_schema():
    """Общий порог и расширенная формула имеют один и тот же расчётный контракт."""
    text = {"type": "string", "minLength": 1, "pattern": r"\S"}

    def choice(kind, up):
        return {
            "kind": kind,
            "owner_up": up,
            "bindings_path": ["data", "model_bindings"],
            "components_path": ["data", "components"],
            "component_field": "component_id",
            "source_field": "state_source",
        }

    variables = {"type": "object", "minProperties": 1, "x-key-prefix": "v", "x-key-separator": "_"}
    expression = {
        "type": "object",
        "title": "Условие состояния",
        "additionalProperties": False,
        "required": ["kind"],
        "x-discriminator": "kind",
        "properties": {
            "kind": enum_field(
                "Способ задания",
                {"threshold": "Сравнить с порогом", "formula": "Формула нескольких величин"},
                default="threshold",
            ),
            "field": {
                **text,
                "title": "Поле модели",
                "x-state-choice": {**choice("field", 2), "unit_field": "unit"},
            },
            "operator": {
                "type": "string",
                "title": "Сравнение",
                "enum": [">=", ">", "<=", "<", "==", "!="],
                "default": ">=",
            },
            "value": number("Порог"),
            "unit": {**text, "title": "Единица порога"},
            "source": {
                **text,
                "title": "Формула",
                "description": "Состояния читаются из выбранной модели. Формула должна вернуть истину или ложь.",
            },
            "state_fields": {
                **variables,
                "title": "Переменные и поля модели",
                "x-key-title": "Переменная в формуле",
                "additionalProperties": {
                    **text,
                    "title": "Поле модели",
                    "x-state-choice": {**choice("field", 3), "unit_map": ["expression", "units"]},
                },
            },
            "units": {
                **variables,
                "title": "Единицы переменных формулы",
                "x-key-title": "Переменная",
                "additionalProperties": {**text, "title": "Единица"},
            },
        },
        "oneOf": kind_variants(
            {
                "threshold": ["field", "operator", "value", "unit"],
                "formula": ["source", "state_fields", "units"],
            }
        ),
    }
    return {
        "type": "object",
        "title": "Условие модели",
        "additionalProperties": False,
        "required": ["name", "component_id", "goal_ids", "phase", "state_source", "expression"],
        "properties": {
            "name": {**text, "title": "Имя условия"},
            "component_id": {**text, "title": "Объект состояния", "x-state-choice": choice("component", 1)},
            "goal_ids": array("Задания для проверки", program_goal_field(), 1, uniqueItems=True),
            "phase": enum_field(
                "Когда проверять",
                {
                    "precondition": "Разрешить начало, когда условие верно",
                    "abort": "Прервать прогноз, когда условие верно",
                },
                default="precondition",
                description="Остановка прогноза не означает физического торможения или команду аппаратуре.",
            ),
            "state_source": {
                **text,
                "title": "Источник состояния модели",
                "x-state-choice": choice("source", 1),
            },
            "expression": expression,
            "approval_state": approval_field(),
        },
    }
