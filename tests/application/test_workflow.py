"""MSB workflow, воспроизводимый outer search и физические fault ensembles."""

import numpy as np
import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.plugins.twin.uncertainty import assess_ensemble, weighted_cvar
from astrometry.ariadna_cases import scientific_intent


@pytest.fixture(scope="module")
def workflow():
    """Интеграционная fixture использует установленный GDS и реальный scientific engine."""
    intent = scientific_intent(scan_count=4)
    intent.scenario.config['objectives'].append({'name': 'elevation_margin', 'source': 'telemetry',
        'metric': 'elevation_margin_deg', 'reduction': 'min', 'direction': 'max', 'unit': 'deg'})
    project = MissionProject(name="workflow")
    project.add_item(intent)
    planner = MissionPlanner(project)
    evaluation = planner.evaluate(intent)
    return planner, intent, evaluation


def test_msb_pipeline_and_domain_restore(workflow):
    """Операции сохраняются полиморфно, L1 получает объявленные физические метрики."""
    planner, intent, evaluation = workflow
    assert evaluation.feasible
    assert set(evaluation.objectives) == {"sigma_ut1", "elevation_margin"}
    assert len(planner.journal.entries) >= 5
    restored = MissionProject.from_dict(planner.project.to_dict())
    # MSB восстанавливает diagnostics.dynamic_feedback/dynamic_twin как
    # типизированные объекты; каноническое содержимое и расчёт сохраняются.
    assert restored.to_dict() == planner.project.to_dict()
    from_restored = MissionPlanner(restored).evaluate(restored.get_item(intent.name))
    assert from_restored.to_dict() == evaluation.to_dict()
    repeated = planner.evaluate(intent)
    assert repeated.to_dict() == evaluation.to_dict()


def test_fault_strata_common_random_numbers(workflow):
    """Трёхстанционная сеть теряет EOP при потере станции; редкий stratum взвешен корректно."""
    planner, _, evaluation = workflow
    evaluation = evaluation.clone()
    config = {"seed": 17, "samples_per_stratum": 2, "remove_failed_stations": True,
              "fault_strata": [{"name": "nominal", "probability": .99, "changes": []},
                               {"name": "lost-station", "probability": .01,
                                "changes": [{"path": ["stations", 0, "available"], "value": False}]}]}
    # Поле availability должно существовать в редактируемой схеме.
    evaluation.schedule.scenario.config["stations"][0]["available"] = True
    evaluation.schedule = planner.check(evaluation.schedule)
    first = assess_ensemble(evaluation.schedule, planner.registry, config)
    second = assess_ensemble(evaluation.schedule, planner.registry, config)
    assert first == second
    assert first["success_probability"] == pytest.approx(.99)
    assert first["cvar_exposure_loss"] == pytest.approx(.2)
    assert first['network_availability']['structural_redundancy'] == 0
    assert first['strata'][1]['sample_minimum_redundancy_range'] == [-1, -1]
    assert first['strata'][1]['structural_bottleneck']
    assert not first['strata'][1]['structural_zero_redundancy']  # Уже нехватка, а не ровно нулевой запас.
    assert first["inference"]["sample_count"] == 2
    assert first["success_interval"][0] < .99 < first["success_interval"][1]
    assert all(s["science"]["metrics"]["observations"] == 0 for s in first["samples"] if not s["success"])


def test_cvar_fractional_quantile():
    """Дробная масса worst quantile: среднее worst 25% равно 3, а не 2."""
    assert weighted_cvar([0, 1, 4], [.5, .3, .2], .75) == pytest.approx(3.4)


@pytest.mark.parametrize("representation", ["dictionary", "restored", "stale"])
def test_repair_reuses_only_current_feedback_after_msb_restore(representation):
    """MSB восстанавливает вложенный feedback как Entity; смена плана отменяет его длительности."""
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.domain import DynamicConstraintFeedback, ScheduleCandidate, Violation
    from mission_planner.domain.plans import schedule_hash
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from fixtures.propulsion import demo_intent as recovery_demo

    class RecordingScheduler(GdsScheduler):
        """Изолировать передачу feedback; физический repair проверяет native tutorial 16."""
        def repair(self, schedule, feedback, **options):
            self.received = feedback
            return schedule.clone()

    intent = recovery_demo()
    schedule = ScheduleCandidate(name="checked-recovery", scenario=intent.scenario, goals=intent.goals,
        violations=[Violation(name="short", code="STABILIZATION_TOO_SHORT", message="70 < 79")])
    feedback = DynamicConstraintFeedback(name="native", realized_durations={"recovery:stabilize": 79.},
                                         violations=schedule.violations)
    schedule.diagnostics = {"dynamic_feedback": feedback.to_dict(), "feedback_schedule_hash": schedule_hash(schedule)}
    project = MissionProject(name="feedback-roundtrip")
    project.add_item(schedule)
    if representation != "dictionary":
        project = MissionProject.from_dict(project.to_dict())
        schedule = project.get_item(schedule.name)
        assert isinstance(schedule.diagnostics["dynamic_feedback"], DynamicConstraintFeedback)
    if representation == "stale":
        schedule.scenario.horizon_s += 1.
    engine = RecordingScheduler(physical_checks=False, plugin_id='gds')
    registry = EngineRegistry()
    registry.register(engine)
    planner = MissionPlanner(project, registry=registry)
    engine = planner.registry.get('scheduler', 'gds')
    planner.repair(schedule)
    assert isinstance(engine.received, DynamicConstraintFeedback)
    assert engine.received.realized_durations == ({} if representation == "stale" else {"recovery:stabilize": 79.})
    assert [v.code for v in engine.received.violations] == ["STABILIZATION_TOO_SHORT"]


def test_outer_checkpoint_replays_without_domain_execution(tmp_path):
    """JSON checkpoint продолжает тот же NSGA-II; кэш запрещает повторный expensive evaluation."""
    from fixtures.antenna import demo_intent
    intent = demo_intent(scan_count=2)
    intent.scenario.config['objectives'] = [intent.scenario.config['objectives'][0],
        {'name': 'elevation_margin', 'source': 'telemetry', 'metric': 'elevation_margin_deg',
         'reduction': 'min', 'direction': 'max', 'unit': 'deg'}]
    project = MissionProject(name='checkpoint')
    project.add_item(intent)
    planner = MissionPlanner(project)
    variables = [{"kind": "preferred_start", "goal_id": "scan-0", "bounds": [60., 75.]},
                 {"kind": "preferred_start", "goal_id": "scan-1", "bounds": [180., 195.]}]
    engine = OuterOptimizer()
    one = engine.optimize(intent, variables, planner.evaluate, tmp_path, generations=1, population=4)
    assert one["front"] and one["engine"] == "NSGA2"
    def forbidden(_):
        """Любой повторный физический запуск означает ошибку cache/replay."""
        raise AssertionError("Повторная оценка checkpoint")
    repeat = engine.optimize(intent, variables, forbidden, tmp_path, generations=1, population=4)
    assert repeat == one
    resumed = engine.optimize(intent, variables, planner.evaluate, tmp_path, generations=2, population=4)
    independent = engine.optimize(intent, variables, planner.evaluate, tmp_path / "fresh", generations=2, population=4)
    assert resumed == independent
    assert all(np.isfinite(list(row["objectives"].values())).all() for row in resumed["front"])
