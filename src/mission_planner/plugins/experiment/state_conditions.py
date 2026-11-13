"""Сохраняемые условия на реальные скалярные поля моделей участников."""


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

    expression = {
        "type": "object",
        "title": "Условие состояния",
        "additionalProperties": False,
        "required": ["kind"],
        "x-discriminator": "kind",
        "properties": {
            "kind": {
                "type": "string",
                "title": "Способ задания",
                "default": "threshold",
                "enum": ["threshold", "formula"],
                "x-enum-labels": {"threshold": "Сравнить с порогом", "formula": "Формула нескольких величин"},
            },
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
            "value": {"type": "number", "title": "Порог"},
            "unit": {**text, "title": "Единица порога"},
            "source": {
                **text,
                "title": "Формула",
                "description": "Состояния читаются из выбранной модели. Формула должна вернуть истину или ложь.",
            },
            "state_fields": {
                "type": "object",
                "title": "Переменные и поля модели",
                "minProperties": 1,
                "x-key-title": "Переменная в формуле",
                "x-key-prefix": "v",
                "x-key-separator": "_",
                "additionalProperties": {
                    **text,
                    "title": "Поле модели",
                    "x-state-choice": {**choice("field", 3), "unit_map": ["expression", "units"]},
                },
            },
            "units": {
                "type": "object",
                "title": "Единицы переменных формулы",
                "minProperties": 1,
                "x-key-title": "Переменная",
                "x-key-prefix": "v",
                "x-key-separator": "_",
                "additionalProperties": {**text, "title": "Единица"},
            },
        },
        "oneOf": [
            {
                "properties": {
                    "kind": {"const": "threshold"},
                    "source": False,
                    "state_fields": False,
                    "units": False,
                },
                "required": ["field", "operator", "value", "unit"],
            },
            {
                "properties": {
                    "kind": {"const": "formula"},
                    "field": False,
                    "operator": False,
                    "value": False,
                    "unit": False,
                },
                "required": ["source", "state_fields", "units"],
            },
        ],
    }
    return {
        "type": "object",
        "title": "Условие модели",
        "additionalProperties": False,
        "required": ["name", "component_id", "goal_ids", "phase", "state_source", "expression"],
        "properties": {
            "name": {**text, "title": "Имя условия"},
            "component_id": {**text, "title": "Объект состояния", "x-state-choice": choice("component", 1)},
            "goal_ids": {
                "type": "array",
                "title": "Задания для проверки",
                "minItems": 1,
                "uniqueItems": True,
                "items": {
                    **text,
                    "title": "Наблюдение или передача",
                    "x-options-from": {
                        "paths": [["data", "observations"], ["data", "transfers"]],
                        "value": "id",
                    },
                },
            },
            "phase": {
                "type": "string",
                "title": "Когда проверять",
                "default": "precondition",
                "enum": ["precondition", "abort"],
                "x-enum-labels": {
                    "precondition": "Разрешить начало, когда условие верно",
                    "abort": "Прервать прогноз, когда условие верно",
                },
                "description": "Остановка прогноза не означает физического торможения или команду аппаратуре.",
            },
            "state_source": {
                **text,
                "title": "Источник состояния модели",
                "x-state-choice": choice("source", 1),
            },
            "expression": expression,
            "approval_state": {
                "type": "string",
                "title": "Состояние правила",
                "enum": ["draft", "released"],
                "default": "draft",
                "x-enum-labels": {"draft": "Черновик", "released": "Разрешено для применения"},
            },
        },
    }
