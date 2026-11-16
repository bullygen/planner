"""Локальная OEM → поиск геометрических окон → новая версия входа через MSB.

Путь к OEM и интервал поиска задаёт пользователь. Проект и геометрическая
постановка создаются здесь. Подготовка таблицы не означает физической
проверки аппарата: операции schedule/simulate запускаются пользователем отдельно.
"""
import argparse
import json
from pathlib import Path
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import EngineProfile, ExperimentIntent, Goals, ScenarioSnapshot
from mission_planner.storage.local_project_store import ProjectStore


def build_input(epoch_utc, window_s):
    # M87: ICRF-направление в радианах. Для своего источника задайте координаты
    # из своего каталога; этот фильтр использует геоцентрическую проекцию базы.
    source = {"source_id": "M87", "ra_rad": 3.276086511413598, "dec_rad": 0.216265896885356,
              "frame": "ICRF", "enabled": True}
    return ExperimentIntent(name="orbit-search-input", goals=Goals(name="user-program"), scenario=ScenarioSnapshot(
        name="orbit-search-world", scenario="svlbi", frame="ICRF", epoch_utc=epoch_utc,
        horizon_s=window_s, time_quantum_s=1., sandbox=True, profile=EngineProfile(name="orbit", twin="soap"),
        config={"sources": [source], "science": {"sky_model": {"source_id": source["source_id"]}},
                # Это только выход поиска орбиты. Для simulate заполните геометрию,
                # массу, ориентацию и приводы аппарата явно перед запуском L3.
                "soap_payload": {"simulation": {}, "spacecraft": {}, "forces": {}}},
    ))


def main(args):
    store = ProjectStore(args.data_root)
    project = store.create(args.project)
    with store.lock(args.project):
        intent = build_input(args.search_start_utc, args.window_s)
        project.add_item(intent)
        (store.project_path(project.name) / "files" / "orbit.oem").write_bytes(args.orbit.read_bytes())
        planner = MissionPlanner(project, artifact_store=store)
        search = planner.run_task(intent, orbit_path="orbit.oem",
            search_start_utc=args.search_start_utc, search_end_utc=args.search_end_utc,
            max_mean_projection_m=args.max_mean_projection_m, search_step_s=args.search_step_s,
            max_gap_s=args.max_gap_s, task="search_orbit_windows")
        selected = planner.run_task(search, candidate_index=args.candidate_index,
            soap_step_s=args.soap_step_s, max_rows=100_000, task="materialize_orbit_window")
        store.save(project.name, project)
    assert selected.scenario.config["prepared_orbit"]["artifact"]["sha256"]
    print(json.dumps({"search": search.name, "candidate_count": len(search.candidates),
                      "intent": selected.name, "epoch_utc": selected.scenario.epoch_utc}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--project", default="orbit-example")
    parser.add_argument("--orbit", type=Path, required=True, help="Локальная OEM, UTC и инерциальные координаты")
    parser.add_argument("--search-start-utc", required=True)
    parser.add_argument("--search-end-utc", required=True)
    parser.add_argument("--max-mean-projection-m", type=float, required=True)
    parser.add_argument("--search-step-s", type=float, default=30.)
    parser.add_argument("--max-gap-s", type=float, default=3600.01)
    parser.add_argument("--window-s", type=float, default=60.)
    parser.add_argument("--candidate-index", type=int, default=0)
    parser.add_argument("--soap-step-s", type=float, default=1.)
    main(parser.parse_args())
