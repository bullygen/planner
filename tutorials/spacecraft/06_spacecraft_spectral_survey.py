"""Spacecraft: три направления, сравнение native slew и перенос блока.

python tutorials/spacecraft/06_spacecraft_spectral_survey.py --output build/certification/survey-native.json
Нужен закреплённый SOAP. Координаты, экспозиции и аппаратура явно учебные.
Число точек, экспозиции и окно задаются ниже; это короткий инженерный опыт.
L4 подтверждает экспозиции, не спектральную чувствительность реального прибора.
"""

from planner.errors import PlannerError, error_code
from planner.domain.simulation import native_result_view
import argparse
import json
import time
from pathlib import Path
from planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from soap_adapter.cache import CachedSoapSimulator
from planner.domain import MissionProject
from planner.domain.plans import insert_block, move_block, require_checked
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_block
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


def build_survey_input():
    """Три направления с экспозициями 10 s в общем окне 180 s.

    Разнесение RA на 0.0002 rad требует реального разворота SOAP. Длинный
    научный обзор строится теми же действиями с собственными входами.
    """
    import math
    from copy import deepcopy
    from planner.domain import Goals, ScheduleCandidate
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_intent

    snapshot = build_spacecraft_input(scan_count=1).snapshot
    snapshot.horizon_s, snapshot.time_quantum_s = (180.0, 1.0)
    snapshot.config["resources"] = resource_inputs(snapshot.horizon_s)
    snapshot.config["soap_payload"]["simulation"]["output_step"] = 1.0
    snapshot.config["transition"].update(
        max_native_evaluations=300, idle_hold_parameters={"additional_power_w": 20.0}
    )
    center = snapshot.config["sources"][0]
    sources = [
        {
            **deepcopy(center),
            "source_id": f"synthetic-survey-{i:02}",
            "ra_rad": (center["ra_rad"] + i * 0.0002) % (2 * math.pi),
            "mode": "spectral_survey",
            "priority": 1.0,
            "scientific_value": 1.0,
            "urgency": 0.0,
            "provenance": {
                "synthetic": True,
                "construction": "explicit_RA_offsets_rad",
                "offset_rad": i * 0.0002,
                "not_a_measured_source_catalogue": True,
            },
        }
        for i in range(3)
    ]
    snapshot.config["sources"] = sources
    contract = {
        "required_exposure_s": 10.0,
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "flag_is_calibration_needed": False,
        "instrument": {
            "name": "synthetic-survey-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["sd-receiver"],
            "additional_power_w": 20.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 4000000000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    survey = spectral_survey_intent(
        snapshot,
        sources,
        name="spectral-survey",
        start_s=0.0,
        end_s=snapshot.horizon_s,
        contracts={source["source_id"]: deepcopy(contract) for source in sources},
        orientation={"telescope_axis_body": [1.0, 0.0, 0.0], "reference_axis_body": [0.0, 0.0, 1.0]},
    )
    mission = ScheduleCandidate(
        name="survey-mission", snapshot=snapshot.clone(), goals=Goals(name="mission-goals")
    )
    return mission, survey


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
class NativeSurveyRecorder:
    """Сохраняет receipts настоящего SOAP, не подменяя длительность или состояние."""

    def __init__(self, progress_path, cache_directory):
        import hashlib
        import os
        from planner.plugins.twin.spacecraft.soap_storage import catalogue_root

        inputs = (catalogue_root() / "Files").resolve(strict=True)
        # Повтор использует прежнюю history. При переносе каталога таблиц файлы
        # прежнего опыта сохраняются, новый запуск получает свою history.
        input_location = hashlib.sha256(os.fsencode(inputs)).hexdigest()[:16]
        native = Path(cache_directory) / ("soap-" + input_location)
        native.mkdir(parents=True, exist_ok=True)
        link = native / "Files"
        try:
            link.symlink_to(inputs, target_is_directory=True)
        except FileExistsError:
            if not link.is_symlink() or link.resolve() != inputs:
                raise PlannerError("EXAMPLE_SOAP_CACHE", "Представление таблиц в каталоге кэша SOAP изменилось")
        self.simulator = CachedSoapSimulator(SoapSimulator(data_root=native, auto_update=False), cache_directory)
        self.twin, self.probes, self.progress_path = (SoapTwin(self.simulator), [], progress_path)

    def simulate_nominal(self, schedule, seed=42):
        start = time.monotonic()
        result = self.twin.simulate_nominal(schedule, seed)
        row = {
            "probe": len(self.probes) + 1,
            "seed": seed,
            "horizon_s": schedule.snapshot.horizon_s,
            "actions": len(schedule.actions),
            "success": result.success,
            "elapsed_s": time.monotonic() - start,
            "violations": sorted({v.code for v in result.feedback.violations}),
            "native_cache_hit": self.simulator.last_hit,
            "run_id": native_result_view(result.provenance["soap_result"])["run_id"],
        }
        self.probes.append(row)
        with self.progress_path.open("a") as stream:
            stream.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
        return result


def main(output, *, cache_directory=None):
    """Все рестарты, финальное исполнение и сдвинутый блок проверяются отдельно."""
    output.parent.mkdir(parents=True, exist_ok=True)
    progress_path = output.with_suffix(".probes.jsonl")
    if progress_path.exists():
        raise FileExistsError(f"{error_code('FILE_EXISTS')}: Сохраните прежний журнал или выберите другой output: {progress_path}")
    mission, survey = build_survey_input()
    cache_directory = cache_directory or output.parent / "survey-soap-cache"
    recorder = NativeSurveyRecorder(progress_path, cache_directory)
    started = time.monotonic()
    plan = plan_spectral_survey(
        mission, survey, restarts=2, twin=recorder
    )
    require_checked(plan)
    recorder.simulator.enabled = False
    execution = recorder.simulate_nominal(plan)
    assert execution.success
    dataset = SingleDishObservationEngine().generate(execution)
    science = SingleDishScienceEngine().infer(dataset)
    point_count = len(survey.goals.get_items())
    assert science.metrics["completion_by_survey"][survey.name]["completed_points"] == point_count
    end = survey.snapshot.horizon_s
    block = spectral_survey_block(plan, survey.name, start_s=0.0, end_s=end)
    block.name = survey.name + "-block"
    inserted = insert_block(mission, block, 0.0, {}, name="survey-block-plan")
    # Перенести блок в оставшийся интервал той же миссии.
    shift = min(10.0, end - block.contract.duration["nominal"])
    moved = move_block(inserted, block.name, shift, {}, name="survey-shifted")
    checked = check_schedule(moved, dynamics=True, twin=recorder)
    require_checked(checked)
    resources = execution.final_state["resources"]
    receipt = {
        "status": plan.status,
        "twin_success": execution.success,
        "elapsed_s": time.monotonic() - started,
        "survey_search": plan.diagnostics["survey_search"],
        "science_metrics": science.metrics,
        "science_fidelity": science.fidelity,
        "block_duration_s": block.contract.duration["nominal"],
        "point_count": len(block.children),
        "shifted_block_status": checked.status,
        "block_shift_s": shift,
        "final_resources": resources,
        "probes": recorder.probes,
        "soap_result": native_result_view(execution.provenance["soap_result"]),
        "native_cache": {
            "directory": str(cache_directory),
            "hits": recorder.simulator.hits,
            "misses": recorder.simulator.misses,
            "final_checks_fresh": True,
        },
        "actions": [
            {"goal_id": a.goal_id, "kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s}
            for a in sorted(plan.actions, key=lambda a: a.start_s)
        ],
        "applicability": [
            "synthetic three-point field; not full mission catalogue",
            "sampled SOAP pointing and explicit resource coefficients",
            "exposure completion; no spectral sensitivity model",
        ],
    }
    project = MissionProject(name="native-survey")
    for item in (mission, survey, plan, execution, dataset, science, block, checked):
        project.add_item(item)
    project_path = output.with_suffix(".project.json")
    project_path.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    receipt["project_file"] = str(project_path)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "output": str(output),
                "status": plan.status,
                "completed_points": point_count,
                "block_duration_s": receipt["block_duration_s"],
                "elapsed_s": receipt["elapsed_s"],
            }
        ),
        flush=True,
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/survey-native.json"))
    parser.add_argument(
        "--write-inputs", type=Path, help="Только сохранить intent.json и attributes.json для MSB worker"
    )
    parser.add_argument(
        "--cache-directory", type=Path, help="Cache проверенных native артефактов между попытками"
    )
    args = parser.parse_args()
    if args.write_inputs:
        args.write_inputs.mkdir(parents=True, exist_ok=True)
        _, survey = build_survey_input()
        (args.write_inputs / "intent.json").write_text(
            json.dumps(survey.to_dict(), ensure_ascii=False, indent=2)
        )
        (args.write_inputs / "attributes.json").write_text(
            json.dumps({"restarts": 2}, indent=2)
        )
    else:
        main(args.output, cache_directory=args.cache_directory)
