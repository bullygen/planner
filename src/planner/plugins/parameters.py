"""Паспорта числовых входов плагинов: единицы, источник и область применимости.

ParameterRecord/ParameterRegistry — Python-значения для работы с паспортом.
Канонический сохраняемый формат — версионированный DataProduct через
registry_product/read_registry, со схемой, единицами и происхождением.
Диапазон не превращается в точечное значение; разные конфигурации не объединяются.
"""

import json
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from jsonschema import Draft202012Validator
from referencing import Registry

from planner.errors import PlannerError
from planner.physics.units import convert_value, metric_converter
from planner.ports.schema import check_schema, finite_number, validate_science_data
from planner.storage.local_project_store import digest

FORMAT = "parameter-registry-1.0"
SourceKind = Literal["flight_confirmed", "project_published", "heritage", "literature",
                     "synthetic", "user_assumption", "unknown"]

# Физические размерности общие: ни идентификаторов миссий, ни входов SOAP здесь нет.
QUANTITY_UNITS = {
    "mass": "kg", "power": "W", "energy": "J", "charge": "A h", "voltage": "V",
    "temperature": "K", "heat_capacity": "J/K", "area": "m2", "length": "m",
    "time": "s", "frequency": "Hz", "data_volume": "byte", "data_rate": "bit/s",
    "inertia": "kg m2", "angular_momentum": "N m s", "torque": "N m", "force": "N",
    "angle": "rad", "angular_rate": "rad/s", "irradiance": "W/m2", "flux_density": "Jy",
    "dimensionless": "1", "count": "1",
}


@lru_cache(maxsize=1)
def _schemas():
    """Проверяем содержимое каждой записи отдельно, в паспорте остаётся структура списка."""
    path = Path(__file__).with_name(f"{FORMAT}.schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    check_schema(schema)
    header = deepcopy(schema)
    del header["properties"]["parameters"]["items"]
    validator = Draft202012Validator(header, registry=Registry())
    return {"registry": schema, "header": validator, "record": validator.evolve(schema=schema["$defs"]["parameter"])}


def registry_schema():
    """Полная независимая JSON Schema для DataProduct и форм плагина."""
    return deepcopy(_schemas()["registry"])


def _finite(value, *, field):
    """Отвергнуть bool/NaN/Inf и слишком большие целые до численной конверсии."""
    if not finite_number(value):
        raise PlannerError("PARAMETER_REGISTRY_INVALID", "Нужно конечное число", field=field)


@dataclass(frozen=True)
class ParameterRecord:
    """Одно значение/интервал и его паспорт; все границы заданы в unit записи."""

    parameter_id: str
    label: str
    quantity: str
    unit: str
    value: float | int | None
    parameter_bounds: tuple[float | None, float | None] | None
    source_kind: SourceKind
    calibration_status: str
    coverage: tuple[str, ...]
    model_assumptions: tuple[str, ...]
    source_url_or_ref: str | None
    retrieval_date: str | None
    unknown_reason: str | None = None
    confirmation_ref: str | None = None
    allowed_values: tuple[float | int, ...] | None = None

    def __post_init__(self):
        """Копировать коллекции и проверять даже прямой типизированный Python-вход."""
        for field in ("parameter_bounds", "coverage", "model_assumptions", "allowed_values"):
            value = getattr(self, field)
            if value is not None:
                if not isinstance(value, (list, tuple)):
                    raise PlannerError("PARAMETER_REGISTRY_INVALID", "Нужен список значений", field=field)
                object.__setattr__(self, field, tuple(value))
        _validate_record(self.to_dict())

    def to_dict(self):
        """JSON-совместимая запись без общей изменяемой памяти с паспортом."""
        return {key: list(value) if isinstance(value, tuple) else value for key, value in vars(self).items()}

    @classmethod
    def from_dict(cls, data):
        """Прочитать запись в её собственных областях применимости, без выбора реестра."""
        if not isinstance(data, dict) or any(isinstance(v, tuple) for v in data.values()):
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Нужна запись паспорта в формате JSON")
        try:
            return cls(**data)
        except TypeError as error:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Проверьте поля записи паспорта") from error

    def require_value(self, unit=None):
        """Получить явное число; unknown и диапазон без выбранного числа дают отказ."""
        if self.value is None:
            raise PlannerError("PARAMETER_VALUE_UNKNOWN", "Выберите значение параметра из указанной области",
                               parameter_id=self.parameter_id, reason=self.unknown_reason)
        if self.source_kind == "unknown":
            raise PlannerError("PARAMETER_SOURCE_UNKNOWN", "Укажите источник или явное модельное допущение",
                               parameter_id=self.parameter_id)
        return convert_value(self.value, self.unit, unit or self.unit, field=self.parameter_id)


@dataclass(frozen=True)
class ParameterRegistry:
    """Версия паспорта одной конфигурации; неизменяемая последовательность записей."""

    registry_id: str
    configuration_id: str
    revision: int
    parameters: tuple[ParameterRecord, ...]

    def __post_init__(self):
        """Фиксировать записи; поле frozen не должно удерживать mutable список."""
        if not isinstance(self.parameters, (tuple, list)) or any(
                not isinstance(record, ParameterRecord) for record in self.parameters):
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Нужны типизированные записи параметров")
        object.__setattr__(self, "parameters", tuple(self.parameters))
        validate_science_data(self.to_dict(), _schemas()["header"], code="PARAMETER_REGISTRY_INVALID",
                              invalid_json="Нужны конечные JSON данные", invalid_schema="Паспорт не соответствует схеме")
        if type(self.revision) is not int:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "revision должна быть целым числом")
        seen = set()
        for record in self.parameters:
            if record.parameter_id in seen:
                raise PlannerError("PARAMETER_CONFLICT", "Повтор параметра в паспорте",
                                   parameter_id=record.parameter_id)
            seen.add(record.parameter_id)
            if self.configuration_id not in record.coverage:
                raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Источник не относится к выбранной конфигурации",
                                   parameter_id=record.parameter_id, configuration_id=self.configuration_id)

    def to_dict(self):
        """Паспорт не заявляет SOAP/science/hardware validity по наличию чисел."""
        return {"schema_version": FORMAT, "registry_id": self.registry_id,
                "configuration_id": self.configuration_id, "revision": self.revision,
                "model_fidelity": "parameter_only", "validity_scope": "structural",
                "parameters": [record.to_dict() for record in self.parameters]}

    @property
    def content_hash(self):
        """Hash включает источники, единицы, диапазоны и версию, а не только значения."""
        return digest(self.to_dict())

    @property
    def demonstration(self):
        """Модельные и наследуемые данные требуют видимой пометки интерфейса."""
        return any(record.source_kind in {"synthetic", "user_assumption", "heritage"}
                   for record in self.parameters)

    def get(self, parameter_id):
        """Неизвестное имя не создаёт запись с нулём или единицей по умолчанию."""
        for record in self.parameters:
            if record.parameter_id == parameter_id:
                return record
        raise PlannerError("PARAMETER_NOT_FOUND", "Параметр отсутствует в паспорте", parameter_id=parameter_id)

    @classmethod
    def synthetic(cls, name, definitions, *, assumptions, source, date):
        """Create a registry of teaching coefficients with one shared origin and explicit units."""
        records = [ParameterRecord(parameter_id=key, label=key, quantity=quantity, unit=unit,
                                   value=value, parameter_bounds=None, source_kind='synthetic',
                                   calibration_status='not_calibrated', coverage=[name],
                                   model_assumptions=[assumptions], source_url_or_ref=source, retrieval_date=date)
                   for key, quantity, unit, value in definitions]
        return cls(name, name, 1, records)

    @classmethod
    def from_dict(cls, data):
        """Проверить схему, физические единицы и совместимость источников без сети."""
        fields = _schemas()["registry"]["properties"]
        if (not isinstance(data, dict) or data.keys() != fields.keys()
                or any(data[key] != rule["const"] for key, rule in fields.items() if "const" in rule)
                or not isinstance(data["parameters"], list)):
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Проверьте формат и версию паспорта")
        records = {}
        for row in data["parameters"]:
            key = row.get("parameter_id") if isinstance(row, dict) else None
            if isinstance(key, str) and key in records:
                raise PlannerError("PARAMETER_CONFLICT", "Повтор параметра в паспорте", parameter_id=key)
            records[key] = ParameterRecord.from_dict(row)
        return cls(data["registry_id"], data["configuration_id"], data["revision"], tuple(records.values()))

    def merge(self, other):
        """Объединить согласованные записи одной конфигурации, сохранив обе версии."""
        if self.configuration_id != other.configuration_id:
            raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Паспорта относятся к разным конфигурациям")
        records = {record.parameter_id: record for record in self.parameters}
        for record in other.parameters:
            if record.parameter_id in records and records[record.parameter_id] != record:
                raise PlannerError("PARAMETER_CONFLICT", "Значения или источники параметра противоречат друг другу",
                                   parameter_id=record.parameter_id)
            records[record.parameter_id] = record
        return replace(self, revision=max(self.revision, other.revision) + 1, parameters=tuple(records.values()))


def _validate_record(record):
    """Единицы и границы принадлежат записи, выбор конфигурации — реестру."""
    validate_science_data(record, _schemas()["record"], code="PARAMETER_REGISTRY_INVALID",
                          invalid_json="Нужны конечные JSON данные", invalid_schema="Нарушена схема параметра")
    identifier = record["parameter_id"]
    quantity = record["quantity"]
    if quantity not in QUANTITY_UNITS:
        raise PlannerError("PARAMETER_QUANTITY_UNKNOWN", "Неизвестный контракт физической величины",
                           parameter_id=identifier, quantity=quantity)
    convert = metric_converter(record["unit"], QUANTITY_UNITS[quantity], field=identifier)
    convert(1.)
    if len(set(record["coverage"])) != len(record["coverage"]):
        raise PlannerError("PARAMETER_REGISTRY_INVALID", "Повтор области применимости", parameter_id=identifier)
    bounds = record["parameter_bounds"]
    if bounds is not None:
        if bounds == [None, None]:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Пустой диапазон задаётся null", parameter_id=identifier)
        for bound in bounds:
            if bound is not None:
                _finite(bound, field=identifier)
        if bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Нижняя граница выше верхней", parameter_id=identifier)
    allowed = record.get("allowed_values")
    if allowed is not None and len(set(allowed)) != len(allowed):
        raise PlannerError("PARAMETER_REGISTRY_INVALID", "Повтор допустимого значения", parameter_id=identifier)
    values = ([] if record["value"] is None else [record["value"]]) + (allowed or [])
    for value in values:
        _finite(value, field=identifier)
        if bounds is not None and ((bounds[0] is not None and value < bounds[0])
                                   or (bounds[1] is not None and value > bounds[1])):
            raise PlannerError("PARAMETER_BOUNDS_INVALID", "Значение вне объявленного диапазона",
                               parameter_id=identifier)
        if quantity == "count" and not convert(value).is_integer():
            raise PlannerError("PARAMETER_BOUNDS_INVALID", "Количество должно быть целым", parameter_id=identifier)
    if record["value"] is not None and allowed is not None and record["value"] not in allowed:
        raise PlannerError("PARAMETER_BOUNDS_INVALID", "Значение отсутствует в допустимом наборе", parameter_id=identifier)
    if record["value"] is None and not record.get("unknown_reason"):
        raise PlannerError("PARAMETER_SOURCE_INVALID", "Объясните отсутствие точечного значения", parameter_id=identifier)
    if record["source_kind"] != "unknown" and (not record["source_url_or_ref"] or not record["retrieval_date"]):
        raise PlannerError("PARAMETER_SOURCE_INVALID", "Укажите источник и дату его проверки", parameter_id=identifier)
    if record["source_kind"] == "flight_confirmed" and not record.get("confirmation_ref"):
        raise PlannerError("PARAMETER_SOURCE_INVALID", "Лётное подтверждение требует внешнего evidence",
                           parameter_id=identifier)
    if record.get("confirmation_ref") and record["source_kind"] != "flight_confirmed":
        raise PlannerError("PARAMETER_SOURCE_INVALID", "Не смешивайте лётный и проектный источники",
                           parameter_id=identifier)
    if record["retrieval_date"] is not None:
        try:
            parsed = date.fromisoformat(record["retrieval_date"])
            if parsed.isoformat() != record["retrieval_date"]:
                raise ValueError("Нужна полная дата")
        except ValueError as error:
            raise PlannerError("PARAMETER_SOURCE_INVALID", "Дата источника должна иметь вид YYYY-MM-DD",
                               parameter_id=identifier) from error


def registry_product(registry, *, name="parameter-passport", provenance=None):
    """Сохранить паспорт через существующий DataProduct; новый MSB класс не нужен."""
    from planner.domain import DataProduct
    return DataProduct(name=name, format_id=FORMAT, data=registry.to_dict(), data_schema=registry_schema(),
                       provenance={**deepcopy(provenance or {}), "parameter_registry_hash": registry.content_hash,
                                   "demonstration": registry.demonstration, "validity_scope": "structural"})


def read_registry(product):
    """Потребитель повторно проверяет формат независимо от редактируемой data_schema."""
    from planner.domain import DataProduct
    if not isinstance(product, DataProduct) or product.format_id != FORMAT:
        raise PlannerError("DATA_FORMAT_MISMATCH", "Нужен паспорт параметров", expected=FORMAT)
    registry = ParameterRegistry.from_dict(product.data)
    if product.provenance.get("parameter_registry_hash") != registry.content_hash:
        raise PlannerError("PARAMETER_REGISTRY_CHANGED", "Содержимое паспорта не соответствует его hash")
    return registry
