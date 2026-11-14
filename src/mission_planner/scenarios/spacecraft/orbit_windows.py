"""КРСДБ: орбитальные кандидаты и переносимая конфигурация выбранного сеанса.

Здесь нет ранжирования по придуманному science proxy: только существующий
геометрический фильтр OrbitTable. Качество изображения считает штатный L4.
"""

import math
import tempfile
from copy import deepcopy
from pathlib import Path

from astropy.time import TimeDelta

from mission_planner.plugins.twin.spacecraft.soap_adapter.orbit_files import prepare_orbit_file
from mission_planner.domain import CandidateSearchResult
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.storage.local_project_store import digest, file_digest, safe_path


def _orbit_path(store, project_id, reference):
    """Проверить immutable source OEM перед чтением или производным преобразованием."""
    path = safe_path(store.project_path(project_id), reference.relative_path)
    if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
        raise PlannerError("ORBIT_ARTIFACT_CHANGED", "Исходная OEM не соответствует сохранённому hash")
    return path


def search_windows(intent, store, project_id, *, orbit_path, search_start_utc, search_end_utc,
                   max_mean_projection_m, search_step_s, max_gap_s, max_search_samples=1_000_000, source_id=None):
    """Зафиксировать OEM из files проекта и найти окна длиной intent.horizon_s.

    Ограничение числа отсчётов — явный вычислительный бюджет. Координаты берутся
    из явно выбранного source_id либо источника sky_model. L4 не требуется;
    даты качества калибраторов не меняются при поиске.
    """
    if intent.scenario.scenario != "svlbi":
        raise PlannerError("ORBIT_SCENARIO_INVALID", "Поиск предназначен для КРСДБ")
    if store is None:
        raise PlannerError("ORBIT_STORE_REQUIRED", "Поиск орбиты требует хранилища проекта")
    path = safe_path(store.project_path(project_id) / "files", orbit_path)
    reference = store.put_artifact_file(project_id, path, role="svlbi-source-orbit", media_type="text/plain")
    orbit = OrbitTable(_orbit_path(store, project_id, reference), max_gap_s=max_gap_s)
    left, right = [float(orbit.offsets(t, [0.])[0]) for t in (search_start_utc, search_end_utc)]
    if (type(search_step_s) not in (int, float) or not 0 < search_step_s < math.inf
            or type(max_search_samples) is not int or max_search_samples < 2
            or not math.isfinite(left) or not math.isfinite(right)
            or (right - left) / search_step_s + 2 > max_search_samples):
        raise PlannerError("ORBIT_SEARCH_BUDGET", "Проверьте шаг поиска и max_search_samples")
    if source_id is None:
        source_id = intent.scenario.config.get('science', {}).get('sky_model', {}).get('source_id')
    if not isinstance(source_id, str) or not source_id:
        raise PlannerError('SOURCE_REQUIRED', 'Выберите source_id для геометрического поиска орбиты')
    sources = [s for s in intent.scenario.config["sources"] if s["source_id"] == source_id]
    if len(sources) != 1:
        raise PlannerError("SOURCE_UNAVAILABLE", "Нужен один каталожный источник с выбранным source_id")
    parameters = {"search_start_utc": search_start_utc, "search_end_utc": search_end_utc,
                  "max_mean_projection_m": max_mean_projection_m, "search_step_s": search_step_s,
                  "max_gap_s": max_gap_s, "max_search_samples": max_search_samples, "source_id": source_id}
    candidates = orbit.projected_windows(sources[0], window_s=intent.scenario.horizon_s,
        max_mean_projected_baseline_m=max_mean_projection_m, step_s=search_step_s,
        start_offset_s=left, end_offset_s=right)
    for index, window in enumerate(candidates):
        epoch = orbit.epoch + TimeDelta(window["start_offset_s"], format="sec")
        epoch.precision = 9
        window.update(candidate_index=index, epoch_utc=epoch.utc.isot + "Z")
    return CandidateSearchResult(name="orbit-search", intent=intent.clone(), format_id="orbit-windows-1.0", artifacts={"orbit": reference}, parameters=parameters,
        context=deepcopy(sources[0]), candidates=candidates,
        provenance={"parent_hash": digest(intent.to_dict()), "orbit": orbit.provenance,
                    "selection_stage": "geocentric_geometry_only", "physical_execution_confirmed": False})


def materialize_window(search, store, project_id, *, candidate_index, soap_step_s, max_rows=2_000_000):
    """Сохранить новую задачу и content-addressed OEM; native исполнение не запускается.

    Относительные окна целей/станций — шаблон сеанса. Абсолютные даты evidence
    остаются прежними. Frozen блок нельзя неявно перенести в новую эпоху.
    """
    if (not isinstance(search, CandidateSearchResult) or search.format_id != "orbit-windows-1.0" or type(candidate_index) is not int
            or not 0 <= candidate_index < len(search.candidates)):
        raise PlannerError("ORBIT_CANDIDATE_INVALID", "Укажите существующий candidate_index")
    if store is None:
        raise PlannerError("ORBIT_STORE_REQUIRED", "Подготовка орбиты требует хранилища проекта")
    if search.intent.blocks:
        raise PlannerError("ORBIT_FIXED_BLOCKS", "Выбирайте эпоху до вставки фиксированных блоков")
    candidate = search.candidates[candidate_index]
    orbit = OrbitTable(_orbit_path(store, project_id, search.artifacts["orbit"]), max_gap_s=search.parameters["max_gap_s"])
    epoch = orbit.epoch + TimeDelta(candidate["start_offset_s"], format="sec")
    epoch.precision = 9
    epoch_utc = epoch.utc.isot + "Z"
    temporary_root = store.project_path(project_id) / "tmp"
    temporary_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="orbit-", dir=temporary_root) as directory:
        prepared = prepare_orbit_file(orbit, Path(directory), epoch_utc=epoch_utc,
            horizon_s=search.intent.scenario.horizon_s, step_s=soap_step_s, max_rows=max_rows)
        artifact = store.put_artifact_file(project_id, prepared["path"], role="svlbi-prepared-orbit", media_type="text/plain")
    result = search.intent.clone()
    result.initial_schedule = None
    result.scenario.epoch_utc = epoch_utc
    config = deepcopy(result.scenario.config)
    payload = config["soap_payload"]
    payload["simulation"].update(start_time=epoch_utc.removesuffix("Z"), interval=result.scenario.horizon_s,
                                 step=soap_step_s)
    payload["simulation"].pop("orbit_file", None)
    payload["spacecraft"]["state_vector"] = prepared["initial_state_vector"]
    # Таблица задаёт траекторию; моменты и динамика ориентации остаются исходными.
    payload["forces"].update(gravity_force=False, outer_gravity=False, solar_pressure_force=False)
    config["prepared_orbit"] = {"artifact": artifact.to_dict(), "provenance": prepared["provenance"],
                                "initial_state_vector": prepared["initial_state_vector"]}
    result.scenario.config = config
    result.provenance = deepcopy(result.provenance) | {
        "orbit_window_search": search.name, "orbit_window_search_hash": digest(search.to_dict()),
        "candidate_index": candidate_index, "candidate": deepcopy(candidate),
        "time_context": "relative session template; absolute evidence dates preserved",
        "requires_scheduling": True,
    }
    result.name = "orbit-intent-" + digest(result.to_dict())[:20]
    return result
