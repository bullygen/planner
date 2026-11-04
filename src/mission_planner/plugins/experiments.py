"""Версионированный протокол исследования: данные для существующих MSB задач.

Гипотеза, выборка, методы, метрики и бюджеты входят в один hash до расчёта.
Здесь нет исполнителя физики, нового MSB superclass или импорта из JSON.
"""

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry

from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value, physical_unit
from mission_planner.plugins.parameters import ParameterRegistry
from mission_planner.storage.local_project_store import digest, json_bytes

PROTOCOL_FORMAT = "experiment-protocol-1.0"
RUN_FORMAT = "experiment-run-1.0"
SCOPES = ("structural", "model_feasible", "SOAP_dynamic", "science_evaluated")
SPLITS = ("train", "validation", "test", "ood_test", "hidden_benchmark")


@lru_cache(maxsize=1)
def _schema():
    """Схема поставляется с плагином и не загружается из сети."""
    result = json.loads(Path(__file__).with_name(PROTOCOL_FORMAT + ".schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(result)
    return result


def protocol_schema():
    return deepcopy(_schema())


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class MetricDefinition:
    """Определение скалярного показателя с единицей и необходимым видом проверки."""

    metric_id: str
    label: str
    definition: str
    unit: str
    direction: str
    scope: str
    kind: str
    required: bool = True
    requires_identifiable: bool = False

    def __post_init__(self):
        if (any(not isinstance(value, str) or not value.strip() for value in
                (self.metric_id, self.label, self.definition)) or self.direction not in ("min", "max")
                or self.scope not in SCOPES or self.kind not in ("science", "engineering", "compute", "diagnostic")
                or type(self.required) is not bool or type(self.requires_identifiable) is not bool):
            raise PlannerError("EXPERIMENT_METRIC_INVALID", "Нужны смысл, единица, направление и scope метрики")
        physical_unit(self.unit)

    def to_dict(self):
        return {key: getattr(self, key) for key in self.__dataclass_fields__}


def _validated(data):
    """Структура и межполевые связи; научная истинность гипотезы этим не доказывается."""
    if not isinstance(data, dict):
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен JSON объект протокола")
    value = deepcopy(data)
    expected_hash = value.pop("protocol_hash", None)
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
            pass
        error = next(Draft202012Validator(_schema(), registry=Registry()).iter_errors(value), None)
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Протокол должен быть конечными JSON данными") from error
    if error is not None:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Протокол не соответствует схеме",
                           path=list(error.absolute_path), reason=error.message)
    if type(value["revision"]) is not int:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "revision должна быть целым числом")
    methods = [item["method_id"] for item in value["methods"]]
    baseline = value["baseline_methods"]
    if len(set(methods)) != len(methods) or len(set(baseline)) != len(baseline) or not set(baseline) <= set(methods):
        raise PlannerError("EXPERIMENT_METHOD_INVALID", "Нужны уникальные методы и baseline из их состава")
    metrics = [MetricDefinition(**row) for row in value["metrics"]]
    if len({metric.metric_id for metric in metrics}) != len(metrics):
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "Повтор идентификатора метрики")
    value["metrics"] = [metric.to_dict() for metric in metrics]
    metric_map = {metric.metric_id: metric for metric in metrics}
    for rule in value["fidelity_policy"]["promotion_rules"]:
        if rule["metric_id"] not in metric_map or not _finite(rule["threshold"]):
            raise PlannerError("EXPERIMENT_FIDELITY_INVALID", "Неизвестная метрика или порог уточнения")
        convert_value(rule["threshold"], rule["unit"], metric_map[rule["metric_id"]].unit, field=rule["metric_id"])
    for key, record in value["parameter_registry"].items():
        value["parameter_registry"][key] = ParameterRegistry.from_dict(record).to_dict()
    case_ids, family_splits, input_families = set(), {}, {}
    for case in value["inputs"]["cases"]:
        if case["case_id"] in case_ids:
            raise PlannerError("EXPERIMENT_CASE_INVALID", "Повтор ID входного случая")
        case_ids.add(case["case_id"])
        identity = digest(case["snapshot"])
        if case.get("input_hash", identity) != identity:
            raise PlannerError("EXPERIMENT_INPUT_CHANGED", "Snapshot не соответствует объявленному hash")
        case["input_hash"] = identity
        family = case["family_id"]
        previous = family_splits.setdefault(family, case["split"])
        if previous != case["split"] or case["split"] not in SPLITS:
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Одно семейство не может пересекать splits")
        previous_family = input_families.setdefault(identity, family)
        if previous_family != family:
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Одинаковый snapshot нельзя выдать за независимые семейства")
    declared = value["uncertainty"]["families"]
    if len(set(declared)) != len(declared) or set(declared) != set(family_splits):
        raise PlannerError("EXPERIMENT_CASE_INVALID", "Матрица families должна совпадать со случаями")
    seen = set()
    for split, families in value["partitions"].items():
        if len(set(families)) != len(families) or seen.intersection(families):
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Семейства splits должны быть непересекающимися")
        if any(family_splits.get(family) != split for family in families):
            raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Partition не соответствует case split")
        seen.update(families)
    if seen != set(family_splits):
        raise PlannerError("EXPERIMENT_SPLIT_LEAKAGE", "Каждое семейство должно иметь явный split")
    seeds = value["uncertainty"]["seeds"]
    if len(set(seeds)) != len(seeds) or any(type(seed) is not int for seed in seeds):
        raise PlannerError("EXPERIMENT_SEED_INVALID", "Нужны уникальные целые seeds")
    strata = value["uncertainty"]["failure_strata"]
    if len({row["stratum_id"] for row in strata}) != len(strata):
        raise PlannerError("EXPERIMENT_UNCERTAINTY_INVALID", "Повтор stratum_id")
    probabilities = [row["probability"] for row in strata]
    if any(p is not None for p in probabilities) and (
            any(not _finite(p) or not 0 <= p <= 1 for p in probabilities)
            or not math.isclose(math.fsum(probabilities), 1., rel_tol=0., abs_tol=1e-12)
            or any(not isinstance(row["source_ref"], str) or not row["source_ref"].strip() for row in strata)):
        raise PlannerError("EXPERIMENT_UNCERTAINTY_INVALID", "Вероятностная модель требует полной PMF и её источников")
    for interval in value["uncertainty"]["parameter_intervals"]:
        if not all(_finite(interval[key]) for key in ("lower", "upper")) or interval["lower"] > interval["upper"]:
            raise PlannerError("EXPERIMENT_UNCERTAINTY_INVALID", "Неверный интервал параметра")
        registry = value["parameter_registry"].get(interval["registry_id"])
        if registry is None:
            raise PlannerError("EXPERIMENT_UNCERTAINTY_INVALID", "Паспорт интервала отсутствует")
        record = ParameterRegistry.from_dict(registry).get(interval["parameter_id"])
        convert_value(interval["lower"], interval["unit"], record.unit, field=record.parameter_id)
        convert_value(interval["upper"], interval["unit"], record.unit, field=record.parameter_id)
    budget = value["compute_budget"]
    for key, number in budget.items():
        if not _finite(number):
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
        if pair["baseline"] not in baseline or pair["candidate"] not in methods or pair["candidate"] == pair["baseline"]:
            raise PlannerError("EXPERIMENT_METHOD_INVALID", "Неверная пара baseline/candidate")
    if not set(value["aggregation"]["ablations"]) <= set(methods):
        raise PlannerError("EXPERIMENT_METHOD_INVALID", "Ablation должна быть объявленным методом")
    if not set(value["aggregation"]["plots"]) <= set(metric_map):
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "График требует объявленной метрики")
    identity = digest(value)
    if expected_hash is not None and expected_hash != identity:
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Содержимое изменено после фиксации протокола")
    return value


@dataclass(frozen=True)
class ExperimentProtocol:
    """Неизменяемый canonical JSON; наружу возвращаются независимые копии."""

    _canonical: str

    def __post_init__(self):
        try:
            value = json.loads(self._canonical)
        except (TypeError, ValueError) as error:
            raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен JSON протокола") from error
        object.__setattr__(self, "_canonical", json_bytes(_validated(value)).decode("utf-8"))

    @classmethod
    def from_dict(cls, value):
        try:
            return cls(json_bytes(value).decode("utf-8"))
        except (TypeError, ValueError, OverflowError) as error:
            if isinstance(error, PlannerError):
                raise
            raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен конечный JSON протокола") from error

    @property
    def content_hash(self):
        return digest(json.loads(self._canonical))

    def to_dict(self):
        return {**json.loads(self._canonical), "protocol_hash": self.content_hash}

    @property
    def metrics(self):
        return tuple(MetricDefinition(**row) for row in json.loads(self._canonical)["metrics"])

    def revised(self, **changes):
        """Любое изменение смысла получает новую revision и ссылку на старый hash."""
        if set(changes) & {"protocol_hash", "protocol_id", "revision", "parent_protocol_hash", "schema_version"}:
            raise PlannerError("EXPERIMENT_REVISION_INVALID", "Идентичностью версии управляет revised()")
        data = json.loads(self._canonical)
        data.update(deepcopy(changes))
        data.update(revision=data["revision"] + 1, parent_protocol_hash=self.content_hash)
        return type(self).from_dict(data)


def protocol_product(protocol, *, name="experiment-protocol", provenance=None):
    """Сохранить определение штатным DataProduct; поля конфигурации не исполняются."""
    protocol = ExperimentProtocol.from_dict(protocol.to_dict())
    return DataProduct(name=name, format_id=PROTOCOL_FORMAT, data=protocol.to_dict(),
        data_schema=protocol_schema(), provenance={**deepcopy(provenance or {}),
            "protocol_hash": protocol.content_hash, "validity_scope": "structural"})


def read_protocol(product):
    """Повторная проверка не доверяет редактируемой data_schema или названию объекта."""
    if not isinstance(product, DataProduct) or product.format_id != PROTOCOL_FORMAT:
        raise PlannerError("EXPERIMENT_PROTOCOL_INVALID", "Нужен DataProduct экспериментального протокола")
    if "protocol_hash" not in product.data:
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Сохранённый протокол должен содержать hash")
    protocol = ExperimentProtocol.from_dict(product.data)
    if product.provenance.get("protocol_hash") != protocol.content_hash:
        raise PlannerError("EXPERIMENT_PROTOCOL_CHANGED", "Паспорт протокола не совпадает с содержимым")
    return protocol
