"""Одна форма обязательных временных условий и мягких предпочтений программы."""


def condition_schema():
    """Описать стандартный ConstraintSpec; вычисления остаются у общих L2-контрактов."""
    text = {"type": "string", "minLength": 1, "pattern": r"\S"}
    reference = {
        **text,
        "x-options-from": {"paths": [["data", "observations"], ["data", "transfers"]], "value": "id"},
    }

    def expression(soft):
        kinds = ["formula", "suitability", "precedence"] if soft else ["formula", "precedence"]
        properties = {
            "kind": {
                "type": "string",
                "title": "Вид условия",
                "enum": kinds,
                "default": "formula",
                "x-enum-labels": {
                    "formula": "Формула: истина или ложь",
                    "suitability": "Плавная пригодность",
                    "precedence": "Порядок заданий",
                },
            },
            "source": {
                **text,
                "title": "Формула времени",
                "description": "start и duration — секунды от эпохи опыта. Другие величины в общей формуле недоступны.",
            },
            "goal_ids": {
                "type": "array",
                "title": "Задания для условия",
                "minItems": 1,
                "uniqueItems": True,
                "description": (
                    "Укажите задания, к которым относится предпочтение."
                    if soft
                    else "Без списка обязательная формула применяется ко всем заданиям программы."
                ),
                "items": {**reference, "title": "Наблюдение или передача"},
            },
            "before": {**reference, "title": "Предыдущее задание"},
            "after": {**reference, "title": "Последующее задание"},
            "min_gap_s": {
                "type": "number",
                "title": "Не раньше чем через",
                "x-unit": "s",
                "minimum": 0,
                "default": 0,
                "description": "От окончания предыдущего до начала последующего задания.",
            },
            "max_gap_s": {
                "type": "number",
                "title": "Не позже чем через",
                "x-unit": "s",
                "minimum": 0,
                "description": "Оставьте пустым, если верхняя граница не нужна.",
            },
        }
        if soft:
            properties["unsatisfied_suitability"] = {
                "type": "number",
                "title": "Пригодность при невыполненном предпочтении",
                "x-unit": "1",
                "exclusiveMinimum": 0,
                "exclusiveMaximum": 1,
                "description": "Число между 0 и 1: меньшая величина усиливает предпочтение. Ноль запрещён.",
            }
        cases = []
        for kind in kinds:
            pair = kind == "precedence"
            allowed = (
                {"kind", "before", "after", "min_gap_s", "max_gap_s"}
                if pair
                else {"kind", "source", "goal_ids"}
            )
            required = ["before", "after"] if pair else ["source"]
            if soft and not pair:
                required.append("goal_ids")
            if soft and kind != "suitability":
                allowed.add("unsatisfied_suitability")
                required.append("unsatisfied_suitability")
            case = {key: False for key in properties if key not in allowed}
            case["kind"] = {"const": kind}
            if kind == "suitability":
                case["source"] = {
                    **properties["source"],
                    "description": "Верните число в (0, 1]. start и duration заданы в секундах; это предпочтение, не физическая метрика.",
                }
            cases.append({"properties": case, "required": required})
        return {
            "type": "object",
            "title": "Условие",
            "additionalProperties": False,
            "required": ["kind"],
            "x-discriminator": "kind",
            "properties": properties,
            "oneOf": cases,
        }

    units = {
        "type": "object",
        "x-hidden": True,
        "properties": {key: {"const": "s"} for key in ("start", "duration", "min_gap_s", "max_gap_s")},
        "additionalProperties": True,
    }
    return {
        "type": "object",
        "title": "Условие программы",
        "additionalProperties": True,
        "x-discriminator": "kind",
        "required": ["name", "kind", "expression"],
        "properties": {
            "name": {**text, "title": "Имя условия"},
            "kind": {
                "type": "string",
                "title": "Требование",
                "enum": ["hard", "soft"],
                "default": "hard",
                "x-enum-labels": {"hard": "Обязательно выполнить", "soft": "Предпочтительно выполнить"},
            },
            "expression": {"type": "object", "title": "Условие"},
            "units": units,
            "approval_state": {
                "type": "string",
                "title": "Состояние правила",
                "enum": ["draft", "released"],
                "default": "draft",
                "x-enum-labels": {"draft": "Черновик", "released": "Разрешено для применения"},
            },
        },
        "oneOf": [
            {"properties": {"kind": {"const": "hard"}, "expression": expression(False)}},
            {
                "properties": {
                    "kind": {"const": "soft"},
                    "expression": expression(True),
                    "units": {
                        **units,
                        "default": {"suitability": "1"},
                        "required": ["suitability"],
                        "properties": {**units["properties"], "suitability": {"const": "1"}},
                    },
                },
                "required": ["units"],
            },
        ],
    }
