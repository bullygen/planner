"""Расширение антенного опыта через общий Python API приложения.

Показатель относится к размещённым сканам: это средняя длительность выбранных
видов действий, не фактическая экспозиция и не оценка научной чувствительности.
Импорт и фабрики создают только определения; run_example выполняет настоящий
короткий расчёт GDS и антенного исполнителя без научной генерации.
"""
import argparse
import json
from pathlib import Path

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.integration import ScenarioTask, object_schema
from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics

METRIC = 'example_mean_scan_duration_s'


import math
import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def mean_scan_duration(schedule):
    """Вернуть среднюю длительность выбранных действий в секундах.

    Выбор задаётся planning_metrics.action_kinds. Для чужого сценария или
    отсутствующего выбора возвращается пустой словарь; при нуле выбранных
    действий значение None сохраняет неопределённость среднего.
    """
    if schedule.scenario.scenario != 'antennaarray':
        return {}
    metrics = schedule_metrics(schedule)
    if not metrics:
        return {}
    count = metrics['scheduled_actions'][0]
    total = metrics['scheduled_time_s'][0]
    return {METRIC: (total / count if count else None, 's')}


class SummarizePlannedScans(ScenarioTask):
    """Сохранить длительности выбранных антенных сканов проверенного расписания."""

    TASK = 'example_planned_antenna_scans'
    PARAMETERS_SCHEMA = object_schema(error_code='TASK_ARGUMENTS_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('example-antenna-summary-1.0',)

    def run_schedulecandidate(self, obj, attributes):
        """Вернуть DataProduct со средним, количеством и единицами; без L3/L4."""
        require_checked(obj)
        values = mean_scan_duration(obj)
        if not values:
            raise PlannerError('SCENARIO_INPUT', 'Нужно антенное расписание с выбором видов действий')
        metrics = schedule_metrics(obj)
        return self.keep(DataProduct(name='planned-scans', format_id='example-antenna-summary-1.0',
            data={'mean_duration_s': values[METRIC][0],
                  'scheduled_scans': metrics['scheduled_actions'][0],
                  'units': {'mean_duration_s': 's', 'scheduled_scans': '1'}},
            provenance={'schedule_name': obj.name, 'schedule_hash': obj.checked_hash,
                        'scope': 'planned actions; no scientific measurement'}))


def example_intent(*, seed=42, scan_count=1):
    """Создать учебный антенный вход с критерием этого расширения; не рассчитывать."""
    intent = build_antenna_input(seed=seed, scan_count=scan_count)
    intent.scenario.config['planning_metrics'] = {
        'action_kinds': sorted({goal.kind for goal in intent.goals.get_items()})}
    intent.scenario.config['objectives'] = [
        {'name': 'mean_duration', 'source': 'planning', 'metric': METRIC,
         'direction': 'max', 'unit': 's'}]
    return intent


def application_plugin():
    """Объявить показатель и шаг отчёта; физический вход пользователь задаёт отдельно."""
    return ApplicationPlugin(name='example-antenna-statistics',
        tasks=(SummarizePlannedScans,), planning_metric_providers=(mean_scan_duration,))


def run_example():
    """Рассчитать пример и вернуть (оценка, отчёт, планировщик)."""
    from mission_planner.plugins.builtin import application_plugin as builtins
    intent = example_intent()
    project = MissionProject(name='antenna-extension-example')
    project.add_item(intent)
    planner = MissionPlanner(project, plugins=(builtins(), application_plugin()))
    evaluation = planner.evaluate(intent)
    if not evaluation.feasible:
        raise PlannerError('EXAMPLE_INFEASIBLE', 'Учебное расписание не подтверждено')
    report = planner.run_task(evaluation.schedule, task=SummarizePlannedScans.TASK)
    return evaluation, report, planner


def main():
    """Запустить малый опыт; необязательный --output сохраняет JSON отчёта."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    evaluation, report, _ = run_example()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'objectives': evaluation.objectives, 'report': report.data}, ensure_ascii=False))


if __name__ == '__main__':
    main()
