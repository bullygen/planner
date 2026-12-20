"""Версионированный протокол исследования: данные для существующих MSB задач.

Гипотеза, выборка, методы, метрики и бюджеты входят в один hash до расчёта.
Здесь нет исполнителя физики, нового MSB superclass или импорта из JSON.
"""

import json
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.physics.units import physical_unit
from planner.ports.schema import finite_number, packaged_validator, validate_science_data
from planner.storage.local_project_store import digest, json_bytes

PROTOCOL_FORMAT = "experiment-protocol-1.0"
RUN_FORMAT = "experiment-run-1.0"
SCOPES = ("structural", "model_feasible", "SOAP_dynamic", "science_evaluated")


def _validated(value):
    """Структура и межполевые связи; научная истинность гипотезы этим не доказывается."""
    if not isinstance(value, dict):
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен JSON объект протокола")
    expected_hash = value.pop("protocol_hash", None)
    validate_science_data(value, packaged_validator('planner.domain.data', PROTOCOL_FORMAT),
        code="EXPERIMENT_PROTOCOL_INVALID", invalid_json="Протокол должен быть конечными JSON данными",
        invalid_schema="Протокол не соответствует схеме")
    if type(value["revision"]) is not int:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "revision должна быть целым числом")
    methods = {item["method_id"] for item in value["methods"]}
    if len(methods) != len(value["methods"]):
        raise PlannerError("EXPERIMENT_METHOD_INVALID", "Нужны уникальные методы")
    metric_ids = {row["metric_id"] for row in value["metrics"]}
    if len(metric_ids) != len(value["metrics"]):
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "Повтор идентификатора метрики")
    for row in value["metrics"]:
        physical_unit(row["unit"])
    case_ids, family_splits, input_families = set(), {}, {}
    for case in value["cases"]:
        if case["case_id"] in case_ids:
            raise PlannerError("EXPERIMENT_CASE_INVALID", "Повтор ID входного случая")
        case_ids.add(case["case_id"])
        identity = digest(case["snapshot"])
        if case.get("input_hash", identity) != identity:
            raise PlannerError("EXPERIMENT_INPUT_CHANGED", "Snapshot не соответствует объявленному hash")
        case["input_hash"] = identity
        family = case["family_id"]
        if family_splits.setdefault(family, case["split"]) != case["split"]:
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Одно семейство не может пересекать splits")
        if input_families.setdefault(identity, family) != family:
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Одинаковый snapshot нельзя выдать за независимые семейства")
    seeds = value["uncertainty"]["seeds"]
    if len(set(seeds)) != len(seeds) or any(type(seed) is not int for seed in seeds):
        raise PlannerError("EXPERIMENT_SEED_INVALID", "Нужны уникальные целые seeds")
    budget = value["compute_budget"]
    for key, number in budget.items():
        if not finite_number(number):
            raise PlannerError("EXPERIMENT_BUDGET_INVALID", "Нужен конечный бюджет", field=key)
        if key not in ("wall_time_s", "cpu_time_s") and type(number) is not int:
            raise PlannerError("EXPERIMENT_BUDGET_INVALID", "Ресурсный счётчик должен быть целым", field=key)
    if bool(budget["gpu_count"]) != bool(budget["gpu_vram_bytes"]):
        raise PlannerError("EXPERIMENT_BUDGET_INVALID", "Число GPU и VRAM должны быть согласованы")
    if budget["blas_threads"] > budget["cpu_count"]:
        raise PlannerError("EXPERIMENT_BUDGET_INVALID", "BLAS threads превышают число CPU")
    pairings = value["aggregation"]["baseline_pairings"]
    if len({(row["baseline"], row["candidate"]) for row in pairings}) != len(pairings):
        raise PlannerError("EXPERIMENT_METHOD_INVALID", "Повтор сравнения методов")
    for pair in pairings:
        if pair["baseline"] not in methods or pair["candidate"] not in methods or pair["candidate"] == pair["baseline"]:
            raise PlannerError("EXPERIMENT_METHOD_INVALID", "Неверная пара baseline/candidate")
    if not set(value["aggregation"]["plots"]) <= metric_ids:
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "График требует объявленной метрики")
    if expected_hash is not None and expected_hash != digest(value):
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Содержимое изменено после фиксации протокола")
    return value


@dataclass(frozen=True, init=False)
class ExperimentProtocol:
    """Неизменяемый протокол. Внешнее семейство получает независимые копии."""

    _canonical: bytes

    def __init__(self, value):
        object.__setattr__(self, "_canonical", json_bytes(_validated(deepcopy(value))))

    @cached_property
    def content_hash(self):
        return digest(self._canonical)

    def to_dict(self):
        return {**json.loads(self._canonical), "protocol_hash": self.content_hash}

    def revised(self, **changes):
        """Любое изменение смысла получает новую revision и ссылку на старый hash."""
        if set(changes) & {"protocol_hash", "protocol_id", "revision", "parent_protocol_hash", "schema_version"}:
            raise PlannerError("EXPERIMENT_REVISION_INVALID", "Идентичностью версии управляет revised()")
        data = json.loads(self._canonical)
        data.update(changes)
        data.update(revision=data["revision"] + 1, parent_protocol_hash=self.content_hash)
        return type(self)(data)


def _cell(definition, case_id, method_id, seed):
    """Запрос исполнителю и результат должны принадлежать одной матрице."""
    case = next((row for row in definition["cases"] if row["case_id"] == case_id), None)
    method = next((row for row in definition["methods"] if row["method_id"] == method_id), None)
    if case is None or method is None or type(seed) is not int or seed not in definition["uncertainty"]["seeds"]:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Ячейка отсутствует в протоколе")
    return case, method


def protocol_product(protocol, *, name="experiment-protocol", provenance=None):
    """Сохранить определение штатным DataProduct; поля конфигурации не исполняются."""
    return DataProduct(name=name, format_id=PROTOCOL_FORMAT, data=protocol.to_dict(),
        data_schema=deepcopy(packaged_validator('planner.domain.data', PROTOCOL_FORMAT).schema), provenance={**deepcopy(provenance or {}),
            "protocol_hash": protocol.content_hash, "validity_scope": "structural"})


def read_protocol(product):
    """Повторная проверка не доверяет редактируемой data_schema или названию объекта."""
    if not isinstance(product, DataProduct) or product.format_id != PROTOCOL_FORMAT:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен DataProduct экспериментального протокола")
    if "protocol_hash" not in product.data:
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Сохранённый протокол должен содержать hash")
    protocol = ExperimentProtocol(product.data)
    if product.provenance.get("protocol_hash") != protocol.content_hash:
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Паспорт протокола не совпадает с содержимым")
    return protocol
