"""РСДБ космос–Земля. Программа сканов, исполнение SOAP и видности по ARIADNA.

Фабрика создаёт только входы. Ключ --stages выполняет открытую программу по шагам, --run сохраняет общую оценку. Нужны местные JPL/EOP, SoapAdapter и готовый SOAP runtime.
Приёмники, изображение и доступность станций учебные; координаты и параметры
станций заданы по входам CFX, ITRF2014 и отчёту станции IVS.
"""

import argparse
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project

variants = run_path(str(Path(__file__).with_name("variants.py")))
build_interferometry_input = variants["build_interferometry_input"]
ground_inputs = variants["ground_inputs"]
science_settings = variants["science_settings"]
make_intent = variants["make_intent"]
make_world = variants["make_world"]
search_bandwidth = variants["search_bandwidth"]
make_variant = variants["make_variant"]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def run_experiment(planner, project):
    """План GDS, проверка, фактическая орбита SOAP, видности и восстановление яркости."""
    world = project.get_item("space-ground-array")
    # aps:region interferometry v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    visibilities = planner.synthesize(execution, seed=42)
    # aps:node estimate
    image = planner.infer(visibilities)
    # aps:end interferometry
    return checked, execution, visibilities, image


REPORT_SCHEMA = {
    "type": "object",
    "required": ["feasible", "executed_scans", "science_metrics", "metric_units"],
    "properties": {
        "feasible": {"type": "boolean"},
        "executed_scans": {"type": ["integer", "null"], "minimum": 0},
        "science_metrics": {"type": ["object", "null"]},
        "metric_units": {"type": "object"},
    },
    "additionalProperties": False,
}


def make_report(planner, evaluation, *, name="my-interferometry-report"):
    """Схема передачи принадлежит этому опыту; измените её под свой анализ.

    Здесь выбраны число исполненных сканов и метрики научной модели.
    Батарея, накопители, два радиоканала и особый science_score не обязательны.
    Неизвестная наука остаётся None, единицы берутся из ответа L4.
    """
    from planner.domain import DataProduct

    report = DataProduct(
        name=name,
        format_id="my-interferometry-report-1.0",
        data_schema=REPORT_SCHEMA,
        data={
            "feasible": evaluation.feasible,
            "executed_scans": (
                sum(a.kind == "science_scan" for a in evaluation.twin.executed_actions)
                if evaluation.twin
                else None
            ),
            "science_metrics": deepcopy(evaluation.science.metrics) if evaluation.science else None,
            "metric_units": deepcopy(evaluation.science.metric_units) if evaluation.science else {},
        },
        provenance={"evaluation_ref": evaluation.name, "evaluation_fingerprint": evaluation.fingerprint()},
    )
    return planner.configure(planner.project, entity=report.to_dict())


# Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
def local_project(ephemeris, eop):
    """Подставить местные таблицы ARIADNA в редактируемый мир."""
    if eop is None:
        import ariadna_data
        eop = ariadna_data.catalogue_directory() / "EOPC04_14_IAU2000_62-now.cat"
    project = make_project()
    item = project.get_item("svlbi-demo")
    delay = item.scenario.config["science"]["delay_model"]
    del delay["file_refs"]
    delay["ephemeris_path"] = str(ephemeris.expanduser().resolve(strict=True))
    delay["eop_path"] = str(eop.expanduser().resolve(strict=True))
    return project


def main():
    """Сохранить явные входы; --run выполняет GDS, SOAP и ARIADNA."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris", type=Path, required=True)
    parser.add_argument("--eop", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", action="store_true", help="Выполнить планирование, SOAP и полную ARIADNA")
    parser.add_argument("--search", action="store_true", help="Провести поиск L1 с вычислением физики и изображения для вариантов")
    parser.add_argument("--stages", action="store_true", help="Выполнить и сохранить отдельные шаги графа")
    parser.add_argument("--scans", type=int, default=4, help="Число научных сканов, после каждой тройки — калибровка")
    parser.add_argument("--gap-s", type=int, default=0, help="Промежуток между группами обслуживания и скана, с")
    parser.add_argument("--stations", type=int, default=1, help="Максимум видимых наземных станций")
    args = parser.parse_args()
    if args.scans == 4 and args.gap_s == 0 and args.stations == 1:
        project = local_project(args.ephemeris, args.eop)
    else:
        project = make_project(ephemeris_path=args.ephemeris, eop_path=args.eop, scan_count=args.scans,
                               gap_s=args.gap_s, station_count=args.stations)
    intent = project.get_item("svlbi-demo")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.run or args.stages or args.search:
        world = project.get_item('space-ground-array')
        directory = args.output.with_suffix(".run") if args.search else None
        with MissionPlanner(project, run_directory=directory) as planner:
            if args.stages:
                values = run_experiment(planner, project)
                result = {name: value.to_dict() for name, value in zip(
                    ("plan", "execution", "measurements", "estimate"), values, strict=True)}
                args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False))
            if args.run:
                program = planner.prepare(world)
                result = planner.evaluate(program)
                args.output.with_suffix(".result.json").write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
                assert result.feasible and result.science is not None
                report = make_report(planner, result)
                args.output.with_suffix(".report.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            if args.search:
                program = planner.prepare(world)
                front = search_bandwidth(planner, program)
                args.output.with_suffix(".search.json").write_text(json.dumps(front.to_dict(), ensure_ascii=False))
    print(args.output)


if __name__ == "__main__":
    main()
