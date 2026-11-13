"""Антенная сеть: импорт локального ICRF3 и новые ScanIntent через MSB.

Сценарий, станции и scan_intents предоставляет пользователь. Скрипт только
подготавливает версии проекта: реальные суточные GDS/L3/L4 запускаются отдельно
на сервере. Нет скрытой загрузки каталога, SOAP или генерации измерений.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.storage.local_project_store import ProjectStore


def main(args):
    """Сохранить каталог, затем новую задачу, сохранив исходный шаблон."""
    store = ProjectStore(args.data_root)
    with store.lock(args.project):
        project = store.open(args.project)
        planner = MissionPlanner(project, artifact_store=store)
        template = project.get_item(args.intent)
        catalogue = planner.run_task(template, file_path=args.catalogue_file, task='import_icrf3')
        parameters = json.loads(args.candidates.read_text())
        intent = planner.run_task(template, catalogue_name=catalogue.name, **parameters, task='generate_antenna_candidates')
        allocation = (planner.run_task(intent, window_duration_s=args.window_duration_s, task='allocate_antenna_windows')
                      if args.window_duration_s is not None else None)
        store.save(args.project, project)
    print(json.dumps({"catalogue": catalogue.name, "intent": intent.name,
                      "allocation": allocation.name if allocation is not None else None,
                      "candidate_count": len(intent.goals.get_items())}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--intent", required=True)
    parser.add_argument("--catalogue-file", required=True, help="Путь ICRF3 S/X внутри files проекта")
    parser.add_argument("--candidates", type=Path, required=True, help="JSON с scan_intents либо proposal")
    parser.add_argument("--window-duration-s", type=float, help="Подготовить назначение окон; расчёт GDS/L3 не запускается")
    main(parser.parse_args())
