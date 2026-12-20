"""Паспорта конфигурации КА через общий run_task, без новой операции MSB.

Привязка проверяет существующие значения и добавляет provenance в новую версию
intent. Она не заменяет физическую конфигурацию и не превращает диапазон в число.
"""

from datetime import UTC, datetime
from typing import ClassVar

from planner.domain import DataProduct, ExperimentIntent
from planner.errors import PlannerError
from planner.plugins.parameters import FORMAT, ParameterRegistry, read_registry, registry_product
from planner.plugins.twin.spacecraft.telemetry.passport import (
    BINDINGS,
    binding_report,
    configuration_value,
)
from planner.ports.operation import object_schema
from planner.ports.tasks import ProjectTask, project_task


def attach_passport(intent, product):
    """Новая версия intent сохраняет прежние численные поля и ссылку на паспорт."""
    registry = read_registry(product)
    report = binding_report(intent.snapshot, registry)
    result = intent.clone()
    configuration = result.snapshot.config
    configuration["parameter_registry"] = registry.to_dict()
    configuration["parameter_registry_binding"] = {
        "registry_hash": registry.content_hash, "product_name": product.name,
        "source_intent_fingerprint": intent.fingerprint(), "rows": report,
        "demonstration": registry.demonstration, "validity_scope": "structural",
    }
    result.name = "intent-with-passport"
    return result


def capture_existing_registry(model_state, *, configuration_id):
    """Зафиксировать старые явные настройки как допущения, не выдавая их за flight.

    Покрытие ограничено BINDINGS. Остальная конфигурация сохраняется в исходном
    snapshot и не объявляется автоматически паспортизованной.
    """
    if not isinstance(configuration_id, str) or not configuration_id.strip():
        raise PlannerError("PARAMETER_PROFILE_UNKNOWN", "Задайте идентификатор своей конфигурации")
    if model_state.domain not in {"spacecraft", "svlbi"}:
        raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Этот адаптер импорта относится к КА/КРСДБ")
    source_hash = model_state.fingerprint()
    records = []
    for identifier, binding in BINDINGS.items():
        value = configuration_value(model_state.config, binding.path)
        records.append({"parameter_id": identifier, "label": binding.label,
                        "quantity": binding.quantity, "unit": binding.unit, "value": value,
                        "parameter_bounds": None, "source_kind": "user_assumption" if value is not None else "unknown",
                        "calibration_status": "not_calibrated", "coverage": [configuration_id],
                        "model_assumptions": ["Сохранённый вход модели; инженерное происхождение не установлено"],
                        "source_url_or_ref": 'snapshot-sha256:' + source_hash,
                        "retrieval_date": datetime.now(UTC).date().isoformat(),
                        "unknown_reason": "В исходной модели поле отсутствует" if value is None else None})
    return ParameterRegistry.from_dict({"schema_version": FORMAT, "registry_id": "snapshot-" + source_hash[:20],
        "configuration_id": configuration_id, "revision": 1, "model_fidelity": "parameter_only",
        "validity_scope": "structural", "parameters": records})


class ParameterPassport(ProjectTask):
    """Задать значения, единицы и источники параметров опыта или связать опыт с существующим набором."""

    TASK = "parameter_passport"
    CONTRACT_VERSION = "2.0"
    PARAMETERS_SCHEMA = object_schema({'registry': {'type': 'object'}}, required=('registry',),
        error_code='0863_PARAMETER_REQUEST_INVALID')
    PARAMETER_VARIANTS: ClassVar = {'ExperimentIntent': object_schema({'passport_name': {'type': 'string'}},
        required=('passport_name',), error_code='0863_PARAMETER_REQUEST_INVALID')}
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
        registry = ParameterRegistry.from_dict(attributes["registry"])
        return self.keep(registry_product(registry))

    def run_experimentintent(self, obj, attributes):
        """passport_name ссылается на сохранённый DataProduct текущего проекта."""
        product = self.planner.materialize(self.planner.project.get_item(attributes["passport_name"]))
        return self.keep(attach_passport(self.planner.materialize(obj), product))


@project_task("capture_parameter_passport", ('experimentintent',), (DataProduct,),
    parameters_schema=object_schema({'configuration_id': {'type': 'string'}}, required=('configuration_id',),
        error_code='0863_PARAMETER_REQUEST_INVALID'),
    result_formats=(FORMAT,))
def CaptureParameterPassport(context, obj, attributes):
    """Сохранить действующие значения, единицы и источники параметров опыта."""
    # configuration_id — явное имя пользовательской конфигурации, не имя миссии.
    obj = context.planner.materialize(obj)
    registry = capture_existing_registry(obj.snapshot, **attributes)
    return context.keep(registry_product(registry, provenance={"source_intent": obj.name,
        "source_intent_fingerprint": obj.fingerprint(), "binding_scope": list(BINDINGS)}))


@project_task("parameter_passport_view", ('dataproduct',), (dict,), read_only=True,
    parameters_schema=object_schema(error_code='0863_PARAMETER_REQUEST_INVALID'),
    input_formats={"dataproduct": (FORMAT,)})
def ParameterPassportView(context, obj, attributes):
    """Показать единицы, источники и параметры с неизвестными значениями."""
    # Просмотр не обращается к источникам через сеть и не запускает вычисления.
    registry = read_registry(context.planner.materialize(obj))
    return {"configuration_id": registry.configuration_id, "revision": registry.revision,
            "registry_hash": registry.content_hash, "demonstration": registry.demonstration,
            "validity_scope": "structural", "rows": [record.to_dict() | {
                "value_status": "specified" if record.value is not None else
                "range_only" if record.parameter_bounds is not None else "unknown"}
                for record in registry.parameters]}


TASKS = (ParameterPassport, CaptureParameterPassport, ParameterPassportView)
