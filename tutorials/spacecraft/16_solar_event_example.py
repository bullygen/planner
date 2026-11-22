"""Оценивание заданного учебного журнала событий и скалярных измерений.

Данные задаются буквально, без запуска динамики и без выдуманного прибора
для реального аппарата. make_dataset возвращает вход SolarEventScienceEngine;
события служат только для проверки результата детектора по измерениям.
"""

import argparse
import json
import os
from pathlib import Path

from astropy.time import Time

from planner.domain import EngineProfile, MissionProject, ScenarioSnapshot, SyntheticDataset
from planner.plugins.parameters import ParameterRecord, ParameterRegistry
from planner.plugins.science.spacecraft.solar_events import solar_dataset


def make_context():
    """Вернуть окно 0–30 s, два условных события и паспорт порогового детектора."""
    definitions = [
        ("threshold", "irradiance", "W/m2", 5.0),
        ("minimum_exposure", "time", "s", 1.0),
        ("merge_gap", "time", "s", 0.0),
        ("minimum_match_overlap", "time", "s", 0.0),
        ("processing_delay", "time", "s", 1.0),
    ]
    records = [
        ParameterRecord(
            parameter_id=key,
            label=key,
            quantity=quantity,
            unit=unit,
            value=value,
            parameter_bounds=None,
            source_kind="synthetic",
            calibration_status="not_calibrated",
            coverage=["tutorial-detector"],
            model_assumptions=["Заданный скалярный порог, не паспорт аппаратуры"],
            source_url_or_ref="declared-solar-example",
            retrieval_date="2026-11-13",  # Дата публикации учебного набора в репозитории.
        )
        for key, quantity, unit, value in definitions
    ]
    registry = ParameterRegistry("tutorial-detector", "tutorial-detector", 1, records)
    return {
        "schema_version": "solar-event-observations-1.0",
        "instrument_id": "tutorial-detector",
        "event_class": "flare",
        "start_s": 0.0,
        "end_s": 30.0,
        "measurement_unit": "W/m2",
        "parameter_registry": registry.to_dict(),
        "response": {"status": "model_known", **{key + "_parameter": key for key, *_ in definitions}},
        "observation_history_complete": True,
        "event_catalog_complete": True,
        "events": [
            {
                "event_id": name,
                "event_class": "flare",
                "start_s": start,
                "end_s": end,
                "source_ref": "declared-event-catalogue",
            }
            for name, start, end in [("first", 2.0, 5.0), ("second", 10.0, 13.0)]
        ],
    }


def make_measurements():
    """Вернуть три заданных измерения: обнаружение, слабый сигнал и ложную тревогу."""
    return [
        {
            "measurement_id": name,
            "intervals_s": [[start, end]],
            "executed": True,
            "usable": True,
            "signal": signal,
            "delivery_status": "DELIVERED",
            "received_at_s": arrival,
            "source_ref": "declared-observation-log",
        }
        for name, start, end, signal, arrival in [
            ("detected", 2.0, 4.0, 6.0, 6.0),
            ("weak", 10.0, 12.0, 3.0, 14.0),
            ("false-alert", 20.0, 21.0, 7.0, 22.0),
        ]
    ]


def make_dataset():
    """Вернуть SyntheticDataset с явным синтетическим происхождением журнала."""
    scene = ScenarioSnapshot(
        name="solar-event-example",
        scenario="spacecraft",
        epoch_utc=Time(51544.5, format="mjd", scale="utc").isot + "Z",
        horizon_s=30.0,
        time_quantum_s=1.0,
        profile=EngineProfile(name="solar-event-analysis", science="solar_events"),
        sandbox=True,
    )
    return solar_dataset(
        scene,
        context=make_context(),
        measurements=make_measurements(),
        schedule_hash="declared-observation-timeline",
        source_ref="declared-solar-example",
        source_kind="synthetic",
    )


def run_experiment(planner, dataset):
    """Выполнить публичный infer для журнала уже полученных измерений."""
    return planner.infer(dataset)


def make_project(dataset):
    """Поместить выбранный поток измерений в самостоятельный проект анализа."""
    project = MissionProject(name="solar-event-log")
    project.add_item(dataset)
    return project


def main():
    from planner import MissionPlanner
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, help="JSON сохранённого SyntheticDataset с измерениями прибора")
    parser.add_argument("--output", type=Path, help="Файл ScienceEvaluation с событиями и неопределёнными результатами")
    args = parser.parse_args()
    if os.environ.get("APS_SCRIPT_CONTEXT"):
        context = json.loads(Path(os.environ["APS_SCRIPT_CONTEXT"]).read_text())
        if "dataset" in context["inputs"]:
            args.dataset = Path(context["inputs"]["dataset"])
        if "events" in context["outputs"]:
            args.output = Path(context["outputs"]["events"])
    dataset = make_dataset() if args.dataset is None else SyntheticDataset.from_dict(json.loads(args.dataset.read_bytes()))
    project = make_project(dataset)
    with MissionPlanner(project) as planner:
        result = run_experiment(planner, dataset)
    print(result.metrics)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
