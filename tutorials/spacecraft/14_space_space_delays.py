"""Общий опыт двух КА: SoapAdapter, орбиты, полная ARIADNA космос–космос.

Без --run создаются только входы. --run требует локальный JPL и EOP; никакой
замены задержек нет. Это короткий инженерный контроль, без модели шума,
калибровки, видностей, доставки записей или оценки научной точности.
"""

import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from planner.errors import PlannerError, error_code
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
from planner import MissionPlanner, World
from planner.domain import Goals, MissionProject
from planner.physics.astrometry.ariadna_sampling import orbit_sampling_offsets
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument

DELAY_BLOCK_S = 0.2
DELAY_SAMPLE_S = 0.1
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.goals = Goals(name="no-observation-program")
    target = source.snapshot.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "additional_power_w": 2.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 1000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    source = attach_observing_instrument(
        source,
        instrument_id="receiver",
        title="Учебный приёмник",
        position_m=[0.0, 0.0, 0.0],
        quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
        observation_contract=contract,
    )
    source.name = "spacecraft-conditions"
    project = MissionProject(name="mounted-instrument")
    project.add_item(source)
    world = World("observing-program", title="spacecraft-observatory", model=source)
    body = world.spacecraft(name="body", title="Учебный аппарат")
    receiver = world.mount("receiver", on=body, title="Приёмник")
    star = world.source(target["source_id"], name="target", title="Учебный источник")
    world.observe(star, with_instrument=receiver, exposure=2., name="record-signal")
    system = world.build()
    project.add_item(system)
    return (MissionPlanner(project), system)


def make_experiment():
    """Две отдельные орбиты, один источник и общее двухсекундное наблюдение."""
    planner, original = make_observing_system()
    second = planner.project.get_item("spacecraft-conditions").clone()
    second.name = "second-spacecraft"
    second.snapshot.config["soap_payload"]["spacecraft"]["state_vector"][0] += 1.0
    planner.project.add_item(second)
    value = deepcopy(original.data)
    for component in original.data["components"]:
        if "target" not in component["roles"]:
            value["components"].append({**deepcopy(component), "id": "second-" + component["id"]})
    for binding in original.data["model_bindings"]:
        value["model_bindings"].append(
            {
                **binding,
                "input_ref": second.name,
                "component_id": binding["component_id"]
                if binding["component_id"] == "target"
                else "second-" + binding["component_id"],
            }
        )
    value["mounts"].append(
        {**deepcopy(value["mounts"][0]), "instrument_id": "second-receiver", "carrier_id": "second-body"}
    )
    observation = value["observations"][0]
    observation["instrument_ids"].append("second-receiver")
    # Обе орбиты должны покрывать опорные узлы полинома до и после всей экспозиции.
    duration = observation["duration_s"]
    first, last = orbit_sampling_offsets(duration, DELAY_BLOCK_S, DELAY_SAMPLE_S)
    observation["window_s"] = [-first, value["horizon_s"] - (last - duration)]
    value["objectives"] = [
        {
            "name": "observing_time",
            "source": "planning",
            "metric": "scheduled_time_s",
            "direction": "max",
            "unit": "s",
        }
    ]
    system = system_product("space-space-program", value)
    planner.project.add_item(system)
    return (planner, system)


INPUT_VERSIONS = {}


def make_project():
    """Создать обе физические модели и состав, включая версии входов из конструктора."""
    planner, _ = make_experiment()
    with planner:
        return apply_input_versions(planner.project, INPUT_VERSIONS)


PROJECT_CODE = {"format_id": "aps-project-code-2.0", "entrypoint": "main.py:main", "sections": {
    "project": {"symbol": "main.py:make_project", "projection": "snapshot", "versions": "INPUT_VERSIONS"},
    "program": {"symbol": "main.py:run_experiment", "projection": "regions", "region": "dynamics",
                "planner_parameter": "planner", "project_parameter": "project", "graph_name": "two-orbit-execution",
                "inputs": {"world": {"entity": "space-space-program"}}},
}}


def run_experiment(planner, project, world):
    """Привязать выбранный состав, построить план GDS и опубликовать общее исполнение L3."""
    # aps:region dynamics v2
    # aps:node bind
    bound = planner.run_task(world, task="bind_experiment_system")
    # aps:node program
    program = planner.run_task(bound, task="compile_experiment_system")
    # aps:node schedule
    schedule = planner.schedule(program)
    # aps:node check
    candidate = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(candidate)
    # aps:end dynamics
    return project.get_item(execution.name)


def delay_polynomials(planner, execution, *, ephemeris_path=None, eop_path=None, file_refs=None):
    """Прочитать сохранённые траектории двух бортов и получить станционные полиномы ARIADNA."""
    if not execution.success:
        violations = [row.to_dict() for row in execution.feedback.violations]
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {violations}")
    configuration = {
        "engine": "ariadna",
        "stations": {},
        "orbit_frame": "GCRS",
        "orbit_max_gap_s": 5.0,
        **({"file_refs": file_refs} if file_refs is not None else
           {"ephemeris_path": str(ephemeris_path), "eop_path": str(eop_path)}),
        "block_s": DELAY_BLOCK_S,
        "sample_s": DELAY_SAMPLE_S,
        "degree": 3,
        "tropo": False,
    }
    array = AriadnaArrayProgram.from_system(
        planner,
        execution,
        input_refs=["spacecraft-conditions", "second-spacecraft"],
        observation_ids=["record-signal"],
        configuration=configuration,
    )
    polynomials = array.calculate()
    scan = next(a for a in execution.executed_actions if a.goal_id == "record-signal")
    baseline = array.baseline(polynomials, scan.target_id, "spacecraft-conditions", "second-spacecraft",
                              scan.start_s + scan.duration_s / 2)
    return (execution, polynomials, baseline)


def calculate_delays(planner, system, *, ephemeris_path, eop_path):
    execution = run_experiment(planner, planner.project, system)
    return delay_polynomials(planner, execution, ephemeris_path=ephemeris_path, eop_path=eop_path)


def delays_from_bundle(bundle, execution_name, *, ephemeris_path=None, eop_path=None, context=None):
    """Повторить только расчёт задержек по переносимой копии проекта с результатом L3."""
    from planner.domain import ArtifactRef, TwinRunResult
    from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
    from planner.storage.local_project_store import ProjectStore

    with TemporaryDirectory(dir=context["run_directory"] if context else None) as temporary:
        store = ProjectStore(Path(temporary))
        project = store.import_bundle("delay-analysis", bundle)
        execution = project.get_item(execution_name)
        if not isinstance(execution, TwinRunResult):
            raise PlannerError("SYSTEM_SCIENCE_EXECUTION_MISSING", f"В проекте нет выбранного исполнения L3: {execution_name}")
        refs = None
        if context:
            refs = {}
            for key in ("ephemeris", "eop", *CATALOGUES):
                reference = ArtifactRef.from_dict(context["input_refs"][key])
                store.put_artifact_file(project.name, context["inputs"][key], role=reference.role,
                                        media_type=reference.media_type, expected_reference=reference)
                refs[key] = reference.to_dict()
        with MissionPlanner(project, artifact_store=store) as planner:
            return delay_polynomials(planner, execution, ephemeris_path=ephemeris_path, eop_path=eop_path, file_refs=refs)


def run_nominal(planner, system):
    """Общий GDS и два настоящих L3, затем обозначенный номинальный интерфейс L4."""
    from planner.plugins.science_channels import read_channel_result

    run = planner.pipeline(
        {
            "execution": {"operation": "run_task", "obj": system, "task": "evaluate_experiment_system"},
            "analysis": {
                "operation": "run_task",
                "obj": "@execution",
                "task": "analyze_execution_channels",
                "channels": [
                    {
                        "channel_id": "nominal-ariadna",
                        "observation": "ariadna_nominal",
                        "science": "workflow_science",
                    }
                ],
            },
        }
    )
    report = read_channel_result(planner.materialize(run.output))
    assert report["source_execution_success"] and report["workflow_status"] == "COMPLETE"
    assert report["channels"][0]["workflow_placeholder"]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--nominal", action="store_true", help="Пройти L4 без вычисления научных задержек")
    parser.add_argument("--ephemeris", type=Path)
    parser.add_argument("--eop", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--project-bundle", type=Path, help="Переносимый проект с сохранёнными исполнениями L3")
    parser.add_argument("--execution", help="Имя сохранённого общего исполнения для расчёта задержек")
    args = parser.parse_args()
    context = None
    if args.execution and os.environ.get("APS_SCRIPT_CONTEXT"):
        context = json.loads(Path(os.environ["APS_SCRIPT_CONTEXT"]).read_text())
        args.project_bundle = Path(context["inputs"]["project_bundle"])
        args.output = Path(context["outputs"]["polynomials"])
    if bool(args.execution) != bool(args.project_bundle):
        parser.error(str(PlannerError("EXAMPLE_ARGUMENTS_INVALID", "Для сохранённого исполнения укажите и проект, и имя результата")))
    if args.nominal and (args.ephemeris or args.eop or args.execution):
        parser.error(str(PlannerError("EXAMPLE_ARGUMENTS_INVALID", "--nominal не использует научные файлы или сохранённое исполнение")))
    if args.run and not args.nominal and not context and (args.ephemeris is None or args.eop is None):
        parser.error(str(PlannerError("EXAMPLE_ARGUMENTS_INVALID", "--run требует --ephemeris и --eop")))
    if args.execution:
        if not args.run:
            parser.error(str(PlannerError("EXAMPLE_ARGUMENTS_INVALID", "Для расчёта по сохранённому исполнению добавьте --run")))
        execution, polynomials, baseline = delays_from_bundle(args.project_bundle, args.execution,
            ephemeris_path=args.ephemeris, eop_path=args.eop, context=context)
    else:
        project = make_project()
        system = project.get_item(PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"])
        if not args.run:
            print("Подготовлен общий состав:", system.name)
            return
        with MissionPlanner(project) as planner:
            if args.nominal:
                report = run_nominal(planner, system)
                print(json.dumps(report, ensure_ascii=False))
                if args.output:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                return
            execution, polynomials, baseline = calculate_delays(planner, system, ephemeris_path=args.ephemeris, eop_path=args.eop)
    print("Два L3 подтвердили общее наблюдение:", execution.success)
    print("Разность станционных результатов ARIADNA, s:", baseline)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(asdict(polynomials), ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        world = PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]
        write_prepared_inputs(make_project(), context, {"world": world})
    else:
        main()
