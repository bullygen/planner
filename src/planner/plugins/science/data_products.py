"""Форматы каталогов антенн и калибраторов, ответов ALMA; общая сущность — DataProduct.

Проверки выполняются при создании и на каждом предметном входе. Общий MSB
проверяет только декларативную структуру; он не знает физики этих форматов.
"""

import hashlib
from copy import deepcopy

from planner.domain.data import DataProduct, require_table, table_schema as _schema
from planner.physics.astrometry import CALIBRATION
from planner.errors import PlannerError

ICRF3 = "icrf3-sources-1.0"
FLUX = "alma-flux-1.0"
_FLUX_FIELDS = ("requests", "responses", "estimates")


def _flux_valid(product):
    try:
        return len(product.data["requests"]) == len(product.data["responses"]) == len(product.data["estimates"]) and all(
            hashlib.sha256(raw["votable_xml"].encode("utf-8")).hexdigest() == raw["sha256"] == estimate["response_sha256"]
            for raw, estimate in zip(product.data["responses"], product.data["estimates"]))
    except (KeyError, TypeError, AttributeError):
        return False


def require_product(value, format_id):
    """Проверить формат и физические входы, в том числе после JSON roundtrip."""
    if format_id == CALIBRATION:
        from planner.physics.astrometry.calibration import require_catalogue
        return require_catalogue(value)
    if format_id == FLUX:
        return require_table(value, FLUX, *_FLUX_FIELDS, validate=_flux_valid)
    if format_id == ICRF3:
        return require_table(value, ICRF3, "sources", validate=lambda product: "source" in product.artifacts)
    raise PlannerError("DATA_FORMAT_MISMATCH", "Нужны данные требуемого формата", expected=format_id)


def table_product(format_id, *, name, artifact=None, provenance=None, **tables):
    """Create an independent catalogue or ALMA response and check its physical format."""
    fields = _FLUX_FIELDS if format_id == FLUX else ('sources',)
    if not tables.keys() <= set(fields) or (artifact is not None) != (format_id == ICRF3):
        raise PlannerError("DATA_CONTENT_INVALID", "Проверьте таблицы и файл источников", format_id=format_id)
    return require_product(DataProduct(name=name, format_id=format_id,
        data={key: deepcopy(tables.get(key, [])) for key in fields}, data_schema=_schema(*fields),
        artifacts={'source': artifact} if artifact is not None else {}, provenance=provenance or {}), format_id)
