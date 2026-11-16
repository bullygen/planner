"""Форматы каталогов антенн и калибраторов, ответов ALMA; общая сущность — DataProduct.

Проверки выполняются при создании и на каждом предметном входе. Общий MSB
проверяет только декларативную структуру; он не знает физики этих форматов.
"""

import hashlib
import math
from copy import deepcopy

from mission_planner.domain.data import DataProduct
from mission_planner.errors import PlannerError

ICRF3 = "icrf3-sources-1.0"
CALIBRATION = "calibration-catalogue-1.0"
FLUX = "alma-flux-1.0"


def _schema(*fields):
    return {"type": "object", "required": list(fields), "additionalProperties": False,
            "properties": {field: {"type": "array", "items": {"type": "object"}} for field in fields}}


def _calibration_valid(product):
    from mission_planner.physics.astrometry.calibration import measurement_evidence
    try:
        ids = [s["source_id"] for s in product.data["sources"]]
        if len(ids) != len(set(ids)) or any(not isinstance(v, str) or not v for v in ids):
            return False
        for source in product.data["sources"]:
            if (source["frame"] != "ICRF" or not 0 <= source["ra_rad"] < 2 * math.pi
                    or not -math.pi / 2 <= source["dec_rad"] <= math.pi / 2
                    or not 0 <= source["priority"] < math.inf or not source["roles"]
                    or not set(source["roles"]) <= {"flux", "phase", "bandpass", "instrumental"}
                    or not source["measurements"] or type(source.get("enabled", True)) is not bool):
                return False
            for measurement in source["measurements"].values():
                measurement_evidence(measurement)
                if (not measurement["epoch_utc"] or not measurement["evidence_ref"]
                        or not 0 <= measurement["flux_jy"] < math.inf
                        or not 0 <= measurement["compact_fraction"] <= 1
                        or not 0 <= measurement["fractional_variability"] < math.inf):
                    return False
        return True
    except (KeyError, TypeError, ValueError, PlannerError):
        return False


def _flux_valid(product):
    try:
        return len(product.data["requests"]) == len(product.data["responses"]) == len(product.data["estimates"]) and all(
            hashlib.sha256(raw["votable_xml"].encode("utf-8")).hexdigest() == raw["sha256"] == estimate["response_sha256"]
            for raw, estimate in zip(product.data["responses"], product.data["estimates"]))
    except (KeyError, TypeError, AttributeError):
        return False


def require_product(value, format_id):
    """Проверить формат и физические входы, в том числе после JSON roundtrip."""
    product = DataProduct.from_dict(value) if isinstance(value, dict) else value
    if not isinstance(product, DataProduct) or product.format_id != format_id:
        raise PlannerError("DATA_FORMAT_MISMATCH", "Нужны данные требуемого формата", expected=format_id)
    fields = {ICRF3: ("sources",), CALIBRATION: ("sources",), FLUX: ("requests", "responses", "estimates")}[format_id]
    from jsonschema import Draft202012Validator
    valid = Draft202012Validator(_schema(*fields)).is_valid(product.data)
    valid = valid and (format_id != CALIBRATION or _calibration_valid(product))
    valid = valid and (format_id != FLUX or _flux_valid(product))
    valid = valid and (format_id != ICRF3 or "source" in product.artifacts)
    if not valid:
        raise PlannerError("DATA_CONTENT_INVALID", "Данные не проходят проверку физического формата", format_id=format_id)
    return product


def antenna_catalogue(*, name, artifact, sources=None, provenance=None):
    return require_product(DataProduct(name=name, format_id=ICRF3, data={"sources": deepcopy(sources or [])},
        data_schema=_schema("sources"), artifacts={"source": artifact}, provenance=provenance or {}), ICRF3)


def calibration_catalogue(*, name, sources=None, provenance=None):
    return require_product(DataProduct(name=name, format_id=CALIBRATION, data={"sources": deepcopy(sources or [])},
        data_schema=_schema("sources"), provenance=provenance or {}), CALIBRATION)


def flux_snapshot(*, name, requests=None, responses=None, estimates=None, provenance=None):
    return require_product(DataProduct(name=name, format_id=FLUX,
        data={"requests": deepcopy(requests or []), "responses": deepcopy(responses or []), "estimates": deepcopy(estimates or [])},
        data_schema=_schema("requests", "responses", "estimates"), provenance=provenance or {}), FLUX)
