"""Antennaarray §§24–25: экспорт уже сохранённых данных, без запуска L2–L4.

Запуск: python tutorials/antenna/35_antenna_report.py. Значения придуманы только для
демонстрации формата; физический или научный результат ими не подтверждается.
Для настоящего проекта передайте planner.run_task сохранённый PlanEvaluation и task="antenna_report".
"""

import json

from mission_planner.scenarios.antenna.antenna_report import antenna_plan_report
from mission_planner.domain import (EngineProfile, Goals, PlanEvaluation, ScenarioSnapshot,
                                    ScheduleCandidate, ScienceEvaluation)


def example():
    """Минимальный архивный объект: отсутствующий L3 остаётся неподтверждённым."""
    scenario = ScenarioSnapshot(frame="ICRF", name='saved-input', scenario='antennaarray',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=60., time_quantum_s=1.,
        profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='antenna'), config={})
    plan = ScheduleCandidate(name='saved-plan', scenario=scenario, goals=Goals(name='goals'))
    science = ScienceEvaluation(name='saved-science',
        metrics={'successful_baseline_delays': 2, 'sigma_xp_rad': 1e-7},
        metric_units={'successful_baseline_delays': '1', 'sigma_xp_rad': 'rad'},
        applicability=['Искусственный пример структуры, без физического расчёта'])
    evaluation = PlanEvaluation(name='saved-evaluation', schedule=plan, feasible=False, science=science)
    report = antenna_plan_report(evaluation)
    assert not report['feasibility']['ok']
    assert report['science_metrics']['formal_sigma_yp'] is None
    assert report['run_metadata']['l3_simulator_calls'] is None
    return report


if __name__ == '__main__':
    print(json.dumps(example(), ensure_ascii=False, indent=2, allow_nan=False))
