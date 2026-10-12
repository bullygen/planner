"""КРСДБ: загруженная OEM → кандидаты → новая задача без native расчёта.

Используйте существующий проект с ExperimentIntent. После подготовки запустите
schedule/evaluate/compare_orbit_windows отдельным серверным заданием. Файл OEM
должен уже находиться в files проекта. Каталоги и даты качества не выдумываются.
"""

import argparse
import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.storage.local_project_store import ProjectStore


def main(args):
    """Сохранить версии MSB и переносимую таблицу; команды сервера описаны в ORBIT_WINDOWS.md."""
    store = ProjectStore(args.data_root)
    with store.lock(args.project):
        project = store.open(args.project)
        planner = MissionPlanner(project, artifact_store=store)
        search = planner.run_task(project.get_item(args.intent), orbit_path=args.orbit,
            search_start_utc=args.search_start_utc, search_end_utc=args.search_end_utc,
            max_mean_projection_m=args.max_mean_projection_m, search_step_s=args.search_step_s,
            max_gap_s=args.max_gap_s, task='search_orbit_windows')
        result = {"search": search.name, "candidate_count": len(search.candidates)}
        if args.candidate_index is not None:
            if args.soap_step_s is None:
                raise ValueError("Для подготовки выбранного окна задайте --soap-step-s")
            intent = planner.run_task(search, candidate_index=args.candidate_index,
                soap_step_s=args.soap_step_s, max_rows=args.max_rows, task='materialize_orbit_window')
            result.update(intent=intent.name, epoch_utc=intent.scenario.epoch_utc)
        store.save(args.project, project)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--intent", required=True)
    parser.add_argument("--orbit", required=True, help="Относительный путь внутри files проекта")
    parser.add_argument("--search-start-utc", required=True)
    parser.add_argument("--search-end-utc", required=True)
    parser.add_argument("--max-mean-projection-m", type=float, required=True)
    parser.add_argument("--search-step-s", type=float, required=True)
    parser.add_argument("--max-gap-s", type=float, required=True)
    parser.add_argument("--candidate-index", type=int)
    parser.add_argument("--soap-step-s", type=float)
    parser.add_argument("--max-rows", type=int, default=2_000_000)
    main(parser.parse_args())
