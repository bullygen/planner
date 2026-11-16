"""Spacecraft/svlbi: применение внешнего flux к версии каталога без сети и L3.

ALMA не поставляет компактность VLBI или изменчивость. Их значения, даты и
источники остаются независимыми. Антенный сценарий этот модуль не требует.
"""

import hashlib
from copy import deepcopy

from astropy.time import TimeDelta

from mission_planner.plugins.science.astrometry.alma_flux import parse_flux_response
from mission_planner.plugins.science.astrometry.alma_flux import query_parameters
from mission_planner.plugins.science.data_products import require_product, CALIBRATION, FLUX
from mission_planner.physics.instrumentation.instrument_bands import validate_frequency
from mission_planner.physics.instrumentation.instrument_bands import validate_receiver_bands
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.calibration import calibration_time
from mission_planner.physics.astrometry.calibration import measurement_evidence
from mission_planner.storage.local_project_store import digest


def apply_flux_snapshot(catalogue, snapshot, assignments, *, receiver_bands):
    """Создать каталог по явным связям estimate_index → source_id/band.

    Числа заново извлекаются из исходного XML с проверкой hash и запроса.
    Производный estimates не является доверенным источником. Для каждой полосы
    сохраняются query epoch и дата ближайшего измерения, а также сам результат
    ALMA с ошибками и uninterpreted flags. Исходные объекты не изменяются.
    """
    catalogue = require_product(catalogue, CALIBRATION)
    snapshot = require_product(snapshot, FLUX)
    validate_receiver_bands(receiver_bands)
    if not isinstance(assignments, list) or not assignments:
        raise PlannerError("CALIBRATION_UPDATE_INVALID", "Нужны каталог, ALMA snapshot и непустой список assignments")
    sources = deepcopy(catalogue.data["sources"])
    by_id = {source["source_id"]: source for source in sources}
    updated = set()
    try:
        for assignment in assignments:
            if not isinstance(assignment, dict) or set(assignment) != {"estimate_index", "source_id", "band"}:
                raise ValueError("assignment fields")
            index, source_id, band = (assignment[k] for k in ("estimate_index", "source_id", "band"))
            if (type(index) is not int or not 0 <= index < len(snapshot.data["requests"])
                    or (source_id, band) in updated):
                raise ValueError("duplicate assignment or invalid index")
            measurement = by_id[source_id]["measurements"][band]
            request, response = snapshot.data["requests"][index], snapshot.data["responses"][index]
            query = query_parameters(**request, allow_fallback=snapshot.provenance.get("allow_fallback", False))
            raw = response["votable_xml"].encode("utf-8")
            sha256 = hashlib.sha256(raw).hexdigest()
            if sha256 != response["sha256"] or query != response["query"]:
                raise ValueError("response hash or query changed")
            estimate = parse_flux_response(raw, query)
            if not estimate["success"]:
                raise ValueError("failed flux")
            validate_frequency(receiver_bands, band, estimate['frequency_hz'])
            evidence = measurement_evidence(measurement)
            epoch = calibration_time(request["date_utc"] + "T00:00:00Z")
            # ALMA: положительный offset означает измерение ДО query date.
            nearest = epoch - TimeDelta(estimate["nearest_measurement_offset_days"] * 86400., format="sec")
            evidence["flux_jy"] = {
                "epoch_utc": epoch.utc.isot + "Z", "evidence_ref": "sha256:" + sha256,
                "support_epochs_utc": [nearest.utc.isot + "Z"],
                "support_scope": "nearest_measurement_only", "provider": "ALMA Flux Service",
                "source_name": request["source_name"], "frequency_hz": estimate["frequency_hz"],
                "snapshot_name": snapshot.name, "estimate_index": index,
            }
            measurement.update(flux_jy=estimate["flux_jy"], quantity_evidence=evidence,
                               flux_estimate=estimate | {"response_sha256": sha256})
            updated.add((source_id, band))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
        raise PlannerError("CALIBRATION_UPDATE_INVALID", "Проверьте assignments, полосу, исходный XML и запрос ALMA", detail=str(error)) from error
    result = catalogue.clone()
    result.data["sources"] = sources
    result.provenance = deepcopy(catalogue.provenance) | {
        "parent_name": catalogue.name, "parent_hash": digest(catalogue.to_dict()),
        "flux_snapshot_name": snapshot.name, "flux_snapshot_hash": digest(snapshot.to_dict()),
        "flux_assignments": deepcopy(assignments), "other_quality_evidence_preserved": True,
        "receiver_bands": deepcopy(receiver_bands),
    }
    result.name = "calibration-flux-" + digest(result.to_dict())[:20]
    return result


def with_calibration_catalogue(intent, catalogue):
    """Новая версия intent с новым каталогом; прежнее начальное расписание сбрасывается.

    Зафиксированные блоки остаются в intent и потребуют проверки относительно
    нового hash конфигурации штатным L2. Здесь сертификат исполнения не выдаётся.
    """
    catalogue = require_product(catalogue, CALIBRATION)
    if intent.scenario.scenario not in {"spacecraft", "svlbi"}:
        raise PlannerError("CALIBRATION_SCENARIO_INVALID", "Нужны spacecraft/svlbi intent и каталог калибраторов")
    result = intent.clone()
    config = deepcopy(result.scenario.config)
    validate_catalogue_frequencies(catalogue, config.get('receiver_bands'))
    key = "svlbi_calibration" if intent.scenario.scenario == "svlbi" else "calibration"
    config.setdefault(key, {})["catalogue"] = catalogue.to_dict()
    result.scenario.config = config
    result.initial_schedule = None
    result.provenance = deepcopy(intent.provenance) | {
        "parent_name": intent.name, "parent_hash": digest(intent.to_dict()),
        "calibration_catalogue_name": catalogue.name, "calibration_catalogue_hash": digest(catalogue.to_dict()),
        "requires_scheduling": True,
    }
    result.name = "intent-calibration-" + digest(result.to_dict())[:20]
    return result


def validate_catalogue_frequencies(catalogue, receiver_bands):
    """Известные частоты требуют RF контракта; остальным калибровкам он не навязан.

    Смена RF границ не делает старую измеренную частоту совместимой с приёмником.
    Если частота не задана, принадлежность измерения каталожной группе не
    превращается в выдуманную частоту и не требует модели радиоприёмника.
    """
    for source in catalogue.data['sources']:
        for band, measurement in source['measurements'].items():
            records = [measurement.get('flux_estimate', {}),
                       measurement.get('quantity_evidence', {}).get('flux_jy', {})]
            for record in records:
                if 'frequency_hz' in record:
                    validate_frequency(receiver_bands, band, record['frequency_hz'])
