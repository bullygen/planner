"""Явное обновление flux из ALMA для spacecraft/svlbi; не вызывается L2/L3.

REST контракт: Flux Service of the ALMA Source Catalogue, v2.5 (2024),
https://almascience.nrao.edu/documents-and-tools/latest/flux-service-of-the-alma-source-catalogue
Сервис оценивает flux во времени/частоте. Он не измеряет VLBI compactness
или fractional variability; эти характеристики должны иметь своё evidence.
"""

import hashlib
import math
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

from mission_planner.plugins.science.data_products import flux_snapshot
from mission_planner.errors import PlannerError

ENDPOINTS = ("https://almascience.org/sc/flux", "https://asa.alma.cl/sc/flux")
DOCUMENTATION_URL = "https://almascience.nrao.edu/documents-and-tools/latest/flux-service-of-the-alma-source-catalogue"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MAX_RESPONSE_BYTES = 2_000_000


def query_parameters(source_name, date_utc, frequency_hz, *, allow_fallback=False):
    """ISO date → документированный REST запрос, без locale-зависимого месяца."""
    try:
        instant = date.fromisoformat(date_utc)
        if (not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_utc)
                or not isinstance(source_name, str) or not source_name.isascii() or not source_name.strip()
                or len(source_name) > 128 or any(ord(c) < 32 for c in source_name)
                or type(frequency_hz) not in (int, float) or not 0 < frequency_hz < math.inf
                or type(allow_fallback) is not bool):
            raise ValueError("query")
    except (TypeError, ValueError) as error:
        raise PlannerError("ALMA_QUERY_INVALID", "Нужны ASCII имя, ISO дата YYYY-MM-DD, положительная частота Hz и boolean fallback") from error
    return {"NAME": source_name, "DATE": f"{instant.day:02d}-{MONTHS[instant.month-1]}-{instant.year:04d}",
            "FREQUENCY": format(frequency_hz, ".17g"), "MODEL": "0", "WEIGHTED": "true", "VERBOSE": "0",
            "TEST": "false", "FALLBACK": str(allow_fallback).lower()}


def parse_flux_response(data, query):
    """Проверить TABLEDATA, единицы и echo запроса; flags новой версии сохраняются raw."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_RESPONSE_BYTES or re.search(br"<!\s*ENTITY\b", data, re.I):
        raise PlannerError("ALMA_RESPONSE_INVALID", "Пустой/слишком большой XML или объявление ENTITY")
    try:
        # ElementTree не загружает внешнюю DTD, которую публикует ALMA.
        root = ET.fromstring(data)
        for node in root.iter():
            node.tag = node.tag.rsplit("}", 1)[-1]
        tables = list(root.iter("TABLE"))
        if root.tag != "VOTABLE" or len(tables) != 1:
            raise ValueError("one VOTable table required")
        table = tables[0]
        fields, rows = table.findall("FIELD"), table.findall("./DATA/TABLEDATA/TR")
        names = [f.attrib["name"] for f in fields]
        if len(names) != len(set(names)) or len(rows) != 1:
            raise ValueError("ambiguous fields or rows")
        cells = rows[0].findall("TD")
        if len(cells) != len(fields):
            raise ValueError("column count")
        values = dict(zip(names, [(c.text or "").strip() for c in cells]))
        units = {f.attrib["name"]: f.attrib.get("unit") for f in fields}
        status = int(values["StatusCode"])
        if status not in (0, 1, 2, 3):
            raise ValueError("unknown status code")
        result = {"status_code": status, "success": status < 2, "algorithm": "fallback" if status & 1 else "primary_fit",
                  "service_version": values["Version"], "source_name": values["SourceName"],
                  "requested_date": values["Date"], "raw_fields": values}
        if (values["SourceName"] != query["NAME"] or values["Date"].lower() != query["DATE"].lower()
                or not math.isclose(float(values["Frequency"]), float(query["FREQUENCY"]), rel_tol=1e-12)
                or units["Frequency"] != "Hz" or not values["Version"]):
            raise ValueError("query echo, frequency units or version")
        if not result["success"]:
            return result
        if status == 1 and query["FALLBACK"] != "true":
            raise ValueError("unrequested fallback")
        numeric = {"flux_jy": "FluxDensity", "flux_error_jy": "FluxDensityError", "spectral_index": "SpectralIndex",
                   "spectral_index_error": "SpectralIndexError", "nearest_measurement_offset_days": "Nearest Measurement Date"}
        result.update({key: float(values[field]) for key, field in numeric.items()})
        if (any(not math.isfinite(result[key]) for key in numeric) or result["flux_jy"] <= 0
                or result["flux_error_jy"] < 0 or result["spectral_index_error"] < 0
                or any(units[field] not in {"Jy", "Jansky"} for field in ("FluxDensity", "FluxDensityError"))):
            raise ValueError("values or units")
        conditions = values["DataConditions"]
        if not re.fullmatch(r"[0-9]+", conditions):
            raise ValueError("DataConditions")
        result.update(frequency_hz=float(values["Frequency"]), data_conditions_raw=conditions,
                      data_conditions_schema="uninterpreted", quality_fields_provided=["flux_jy", "flux_error_jy"],
                      missing_quality_fields=["compact_fraction", "fractional_variability"])
        # 2026.08.01 реально возвращает 9111; четвёртая цифра не описана v2.5.
        # Новая форма не обрезается и не объявляется автоматически качественной.
        if len(conditions) == 3 and conditions[1:] in {"00", "01", "10", "11"}:
            result.update(data_conditions_schema="flux-service-v2.4-three-digits",
                data_conditions={"measurement_count_capped_at_9": int(conditions[0]),
                                 "frequency_bracketed": conditions[1] == "1", "time_bracketed": conditions[2] == "1"})
        return result
    except (ET.ParseError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError("ALMA_RESPONSE_INVALID", "Ответ ALMA не соответствует проверяемому VOTable контракту", detail=str(error)) from error


def refresh_flux(requests, *, timeout_s=30., allow_fallback=False, endpoints=ENDPOINTS):
    """Получить неизменяемый snapshot; ошибка всех mirrors явно прерывает обновление.

    requests: source_name/date_utc/frequency_hz. Повторный вызов — новая версия
    с UTC временем и SHA256 каждого исходного XML. Текущий catalogue не меняется.
    Fallback — алгоритм ALMA, включаемый явно; переключение endpoint не меняет
    эту настройку. Коды 2/3 сохраняются как неудачные оценки, а не flux=0.
    """
    if (not isinstance(requests, list) or not 1 <= len(requests) <= 100
            or type(timeout_s) not in (int, float) or not 0 < timeout_s <= 120
            or not endpoints or any(endpoint not in ENDPOINTS for endpoint in endpoints)):
        raise PlannerError("ALMA_QUERY_INVALID", "Нужны 1–100 запросов, timeout до 120 s и официальные endpoints")
    queries = []
    for request in requests:
        try:
            queries.append(query_parameters(**request, allow_fallback=allow_fallback))
        except TypeError as error:
            raise PlannerError("ALMA_QUERY_INVALID", "Запрос требует source_name/date_utc/frequency_hz") from error
    responses, estimates = [], []
    for query in queries:
        errors = []
        for endpoint in endpoints:
            url = endpoint + "?" + urllib.parse.urlencode(query)
            try:
                request = urllib.request.Request(url, headers={"Accept": "application/x-votable+xml, application/xml", "User-Agent": "asc-mission-planner/0.1"})
                with urllib.request.urlopen(request, timeout=timeout_s) as response:
                    data = response.read(MAX_RESPONSE_BYTES + 1)
                estimate = parse_flux_response(data, query)
            except (urllib.error.URLError, TimeoutError, OSError, PlannerError) as error:
                errors.append({"endpoint": endpoint, "error": str(error)})
                continue
            record = {"url": url, "query": query, "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                      "sha256": hashlib.sha256(data).hexdigest(), "votable_xml": data.decode("utf-8"), "earlier_errors": errors}
            responses.append(record)
            estimates.append({**estimate, "response_sha256": record["sha256"]})
            break
        else:
            raise PlannerError("ALMA_UNAVAILABLE", "Не удалось получить проверяемый ответ ALMA; прежний каталог сохранён", errors=errors)
    identity = hashlib.sha256(repr([(r["sha256"], r["retrieved_at_utc"]) for r in responses]).encode()).hexdigest()[:16]
    return flux_snapshot(name="alma-flux-" + identity, requests=requests, responses=responses, estimates=estimates,
        provenance={"provider": "ALMA Flux Service", "refresh_is_explicit": True, "quality_complete": False,
                    "documentation": DOCUMENTATION_URL, "allow_fallback": allow_fallback})
