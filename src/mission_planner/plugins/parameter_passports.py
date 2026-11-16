"""Паспорта конфигурации КА через общий run_task, без новой операции MSB.

Привязка проверяет существующие значения и добавляет provenance в новую версию
intent. Она не заменяет физическую конфигурацию и не превращает диапазон в число.
"""

from copy import deepcopy
from datetime import UTC, datetime
from typing import ClassVar

from mission_planner.domain import DataProduct, ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import FORMAT, ParameterRegistry, read_registry, registry_product
from mission_planner.plugins.twin.spacecraft.spacecraft_passport import (
    BINDINGS,
    DEFINITIONS,
    binding_report,
    configuration_value,
)
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


def attach_passport(intent, product):
    """Новая версия intent сохраняет прежние численные поля и ссылку на паспорт."""
    registry = read_registry(product)
    report = binding_report(intent.scenario, registry)
    result = intent.clone()
    configuration = deepcopy(intent.scenario.config)
    configuration["parameter_registry"] = registry.to_dict()
    configuration["parameter_registry_binding"] = {
        "registry_hash": registry.content_hash, "product_name": product.name,
        "source_intent_fingerprint": intent.fingerprint(), "rows": report,
        "demonstration": registry.demonstration, "validity_scope": "structural",
    }
    result.scenario.config = configuration
    result.name = "intent-with-passport"
    return result


def capture_existing_registry(scenario, *, configuration_id):
    """Зафиксировать старые явные настройки как допущения, не выдавая их за flight.

    Покрытие ограничено BINDINGS. Остальная конфигурация сохраняется в исходном
    snapshot и не объявляется автоматически паспортизованной.
    """
    if not isinstance(configuration_id, str) or not configuration_id.strip():
        raise PlannerError("PARAMETER_PROFILE_UNKNOWN", "Задайте идентификатор своей конфигурации")
    if scenario.scenario not in {"spacecraft", "svlbi"}:
        raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Этот адаптер импорта относится к КА/КРСДБ")
    source_hash = scenario.fingerprint()
    records = []
    for identifier, (path, unit) in BINDINGS.items():
        value = configuration_value(scenario.config, path)
        records.append({"parameter_id": identifier, "label": DEFINITIONS[identifier][0],
                        "quantity": DEFINITIONS[identifier][1], "unit": unit, "value": value,
                        "parameter_bounds": None, "source_kind": "user_assumption" if value is not None else "unknown",
                        "calibration_status": "not_calibrated", "coverage": [configuration_id],
                        "model_assumptions": ["Сохранённый вход модели; инженерное происхождение не установлено"],
                        "source_url_or_ref": "scenario-sha256:" + source_hash,
                        "retrieval_date": datetime.now(UTC).date().isoformat(),
                        "unknown_reason": "В исходной модели поле отсутствует" if value is None else None})
    return ParameterRegistry.from_dict({"schema_version": FORMAT, "registry_id": "snapshot-" + source_hash[:20],
        "configuration_id": configuration_id, "revision": 1, "model_fidelity": "parameter_only",
        "validity_scope": "structural", "parameters": records})


class ParameterPassport(ScenarioTask):
    """Создать паспорт параметров или привязать его к новой версии эксперимента."""

    TASK = "parameter_passport"
    CONTRACT_VERSION = "2.0"
    PARAMETERS_SCHEMA = object_schema({'registry': {'type': 'object'}}, required=('registry',),
        error_code='PARAMETER_REQUEST_INVALID')
    PARAMETER_VARIANTS: ClassVar = {'ExperimentIntent': object_schema({'passport_name': {'type': 'string'}},
        required=('passport_name',), error_code='PARAMETER_REQUEST_INVALID')}
    RESULT_TYPES = (DataProduct, ExperimentIntent)

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        """Validate the declared passport, including units, without changing an experiment."""
        if isinstance(obj, ExperimentIntent):
            product = context.materialize(context.project.get_item(attributes['passport_name']))
            attach_passport(context.materialize(obj), product)
        else:
            ParameterRegistry.from_dict(attributes['registry'])

    def run_missionproject(self, obj, attributes):
        """registry содержит явные данные пользователя; готовые паспорта не подставляются."""
        if set(attributes) != {"registry"}:
            raise PlannerError("PARAMETER_REQUEST_INVALID", "Укажите явный registry")
        registry = ParameterRegistry.from_dict(attributes["registry"])
        return self.keep(registry_product(registry))

    def run_experimentintent(self, obj, attributes):
        """passport_name ссылается на сохранённый DataProduct текущего проекта."""
        if set(attributes) != {"passport_name"} or not isinstance(attributes["passport_name"], str):
            raise PlannerError("PARAMETER_REQUEST_INVALID", "Укажите passport_name")
        product = self.planner.materialize(self.planner.project.get_item(attributes["passport_name"]))
        return self.keep(attach_passport(self.planner.materialize(obj), product))


class CaptureParameterPassport(ScenarioTask):
    """Сохранить паспорт существующих настроек, не меняя прежний эксперимент."""

    TASK = "capture_parameter_passport"
    PARAMETERS_SCHEMA = object_schema({'configuration_id': {'type': 'string'}}, required=('configuration_id',),
        error_code='PARAMETER_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (FORMAT,)

    def run_experimentintent(self, obj, attributes):
        """configuration_id — явное имя пользовательской конфигурации, не имя миссии."""
        if set(attributes) != {"configuration_id"}:
            raise PlannerError("PARAMETER_REQUEST_INVALID", "Укажите configuration_id")
        obj = self.planner.materialize(obj)
        registry = capture_existing_registry(obj.scenario, **attributes)
        return self.keep(registry_product(registry, provenance={"source_intent": obj.name,
            "source_intent_fingerprint": obj.fingerprint(), "binding_scope": list(BINDINGS)}))


class ParameterPassportView(ScenarioTask):
    """Показать источники, единицы и неизвестные параметры сохранённого паспорта."""

    TASK = "parameter_passport_view"
    PARAMETERS_SCHEMA = object_schema(error_code='PARAMETER_REQUEST_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {"dataproduct": (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        """Просмотр не обращается к источникам через сеть и не запускает вычисления."""
        if attributes:
            raise PlannerError("PARAMETER_REQUEST_INVALID", "Просмотр не принимает параметры")
        registry = read_registry(self.planner.materialize(obj))
        return {"configuration_id": registry.configuration_id, "revision": registry.revision,
                "registry_hash": registry.content_hash, "demonstration": registry.demonstration,
                "validity_scope": "structural", "rows": [record.to_dict() | {
                    "value_status": "specified" if record.value is not None else
                    "range_only" if record.parameter_bounds is not None else "unknown"}
                    for record in registry.parameters]}


TASKS = (ParameterPassport, CaptureParameterPassport, ParameterPassportView)
