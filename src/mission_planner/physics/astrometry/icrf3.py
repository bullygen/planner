"""Импорт официальной таблицы ICRF3 S/X для антенного сценария; без сети.

Формат и единицы заданы заголовком IERS icrf3sx.txt:
https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt
Ошибка RA в секундах времени, ошибка Dec в угловых секундах. Flux и структура
в этой таблице отсутствуют и не выводятся из точности координат.
"""

import hashlib
import math
import re

from mission_planner.errors import PlannerError

ICRF3_SX_URL = "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt"


def parse_icrf3_sx(data, *, max_sources=10000):
    """Разобрать IERS S/X, сохранив имена, defining flag, ошибки и span измерений.

    Данные не скачиваются. Число строк сверяется с заголовком: усечённый файл
    не становится незаметно полным каталогом. Числа несуществующих quality
    измерений остаются None; ковариация координат хранится отдельно от delays.
    """
    if not isinstance(data, bytes) or len(data) > 8_000_000 or type(max_sources) is not int or max_sources < 1:
        raise PlannerError("ICRF3_INPUT_INVALID", "Нужен файл ICRF3 S/X до 8 MB и положительный max_sources")
    try:
        text = data.decode("utf-8-sig")
        declared = re.search(r"S/X-band coordinates for\s+(\d+)\s+sources of the ICRF3", text)
        if declared is None or not 1 <= int(declared[1]) <= max_sources:
            raise ValueError("S/X header or source budget")
        sources, seen = [], set()
        header, in_rows = False, False
        sha = hashlib.sha256(data).hexdigest()
        for line_number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if line.startswith("ICRF Designation"):
                header = True
                continue
            if header and line.startswith("---"):
                in_rows = True
                continue
            if not in_rows or not line:
                continue
            values = line.split()
            if len(values) not in (18, 19) or values[0] != "ICRF" or not re.fullmatch(r"J\d{6}\.\d[+-]\d{6}", values[1]):
                raise ValueError(f"line {line_number}: source row")
            defining = len(values) == 19
            if defining and values.pop(3) != "D":
                raise ValueError(f"line {line_number}: defining flag")
            _, designation, iers, *fields = values
            hour, minute, second = int(fields[0]), int(fields[1]), float(fields[2])
            degree, arcminute, arcsecond = abs(int(fields[3])), int(fields[4]), float(fields[5])
            sign = -1 if fields[3].startswith("-") else 1
            ra_error, dec_error, correlation, mean_mjd, first_mjd, last_mjd = map(float, fields[6:12])
            counts = list(map(int, fields[12:15]))
            if (not 0 <= hour < 24 or not 0 <= minute < 60 or not 0 <= second < 60
                    or not 0 <= degree <= 90 or not 0 <= arcminute < 60 or not 0 <= arcsecond < 60
                    or degree == 90 and (arcminute != 0 or arcsecond != 0)
                    or not all(math.isfinite(x) for x in (ra_error, dec_error, correlation, mean_mjd, first_mjd, last_mjd))
                    or min(ra_error, dec_error, *counts) < 0 or not -1 <= correlation <= 1
                    or not first_mjd <= mean_mjd <= last_mjd):
                raise ValueError(f"line {line_number}: coordinate/error/span")
            source_id = "ICRF " + designation
            if source_id in seen:
                raise ValueError(f"line {line_number}: duplicate source")
            seen.add(source_id)
            ra_sigma = math.radians(ra_error * 15. / 3600.)
            dec_sigma = math.radians(dec_error / 3600.)
            sources.append({"source_id": source_id, "aliases": [designation, iers, "IERS B" + iers],
                "ra_rad": math.radians((hour + minute / 60. + second / 3600.) * 15.),
                "dec_rad": sign * math.radians(degree + arcminute / 60. + arcsecond / 3600.),
                "frame": "ICRF", "realization": "ICRF3-S/X", "enabled": True,
                "defining": defining, "priority": 1.,
                "quality": {"structure_index": None, "flux_density": None, "custom_weight": 1.},
                "coordinate_covariance_rad2": [[ra_sigma**2, correlation * ra_sigma * dec_sigma],
                                                [correlation * ra_sigma * dec_sigma, dec_sigma**2]],
                "observation_span_mjd": {"mean": mean_mjd, "first": first_mjd, "last": last_mjd},
                "catalogue_counts": dict(zip(("sessions", "delays", "rates"), counts)),
                "provenance": {"source_sha256": sha, "line": line_number, "source_url": ICRF3_SX_URL,
                               "coordinate_model": "static catalogue direction; no proper motion model"}})
        if len(sources) != int(declared[1]):
            raise ValueError("source count differs from header")
        return sources
    except (UnicodeError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError("ICRF3_FORMAT_INVALID", "Файл не соответствует таблице ICRF3 S/X", detail=str(error)) from error
