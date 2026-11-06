"""L4 spacecraft: Single Dish completion по явно разрешённому proxy-контракту.

vision_spacecraft §27 допускает exposure/required_exposure при отсутствии
модели источника и прибора. SNR, Fisher information и физическая точность в этом
случае не вычисляются. Антенная сеть и КРСДБ используют другие L4 engines.
"""

import math

from mission_planner.app.registry import engine_spec
from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.spacecraft import spacecraft_masks as masks
from mission_planner.plugins.science.spacecraft import spacecraft_programs as programs
from mission_planner.scenarios.spacecraft.spacecraft_programs import labels


class SingleDishObservationEngine:
    """Только подтверждённые L3 экспозиции попадают в observation records."""

    SCENARIOS = ("spacecraft",)
    IMPLEMENTATION_FILES = {'observation_masks': 'spacecraft_masks.py', 'program_completion': 'spacecraft_programs.py',
                            'program_labels': '../../../scenarios/spacecraft/spacecraft_programs.py'}
    observation_assessment = staticmethod(masks.data_assessment)

    def __init__(self):
        self.spec = engine_spec(type(self), "observation", "single_dish", physical_source_model=False,
                                observation_assessment=True, hardware_data_masks=True, fault_models=[*masks.KINDS, 'ground_station_unavailable'])

    def exposure_actions(self, schedule):
        """Single Dish: цели, у которых явно задан produces_observations."""
        goals = {g.name for g in schedule.goals.get_items() if g.parameters.get("produces_observations")}
        return [a.name for a in schedule.actions if a.goal_id in goals]

    def generate(self, twin, seed=42):
        """Экспозиция не эквивалентна научной точности; predicted_snr остаётся null."""
        from mission_planner.scenarios.spacecraft.spacecraft_programs import validate
        validate(twin.schedule.scenario, twin.schedule.goals.get_items())
        if any(g.parameters.get('fixed_session_id') is not None for g in twin.schedule.goals.get_items()):
            raise PlannerError('SCIENCE_PROFILE_MISMATCH', 'Для смешанной программы нужен mission_observation')
        from mission_planner.scenarios.spacecraft.spacecraft_calibration import calibration_violations
        calibration_errors = calibration_violations(twin.schedule)
        invalid_calibration = {name for error in calibration_errors for name in error.activity_ids}
        executed = {a.goal_id: a for a in twin.executed_actions}
        losses = masks.execution_losses(twin)
        goals = {g.name: g for g in twin.schedule.goals.get_items() if g.parameters.get("produces_observations")}
        scheduled = {a.goal_id for a in twin.schedule.actions}
        records, usable = [], {}
        for action in twin.executed_actions:
            if action.goal_id not in goals:
                continue
            goal = goals[action.goal_id]
            flags = ["exposure_proxy", "source_instrument_model_unavailable"]
            calibration = executed.get(goal.parameters.get('calibration_goal_id'))
            bands = action.parameters.get('bands') or [None]
            calibration_ok = (not goal.parameters.get("flag_is_calibration_needed") or
                              calibration is not None and action.name not in invalid_calibration and all(
                                  masks.complete(twin.schedule, calibration, band, losses=losses) for band in bands))
            by_band = [{'band': band, 'intervals_s': masks.usable_intervals(twin.schedule, action, band, losses=losses)
                        if not goal.parameters.get('flag_is_calibration_needed') or calibration is not None and
                        action.name not in invalid_calibration and masks.complete(twin.schedule, calibration, band, losses=losses)
                        else []} for band in bands]
            intervals = masks.intersect(row['intervals_s'] for row in by_band)
            usable[action.name] = intervals
            exposure = masks.duration(intervals)
            fraction = min(1., exposure / goal.duration_s)
            if not goal.parameters.get("partial_science_allowed", False) and fraction < 1:
                fraction = 0.
            if not calibration_ok:
                flags.append("calibration_data_unavailable")
                if calibration is None:
                    flags.append("calibration_not_executed")
            if exposure < action.duration_s:
                flags.append('observation_data_loss')
            if action.kind == "scan_bkna":
                flags.append("bkna_duration_resource_contract_only")
            records.append({"observation_id": action.name, "target_id": action.target_id,
                            "goal_id": action.goal_id, "exposure_s": exposure,
                            "executed_exposure_s": action.duration_s, "usable_intervals_s": intervals,
                            "bands": by_band,
                            "required_exposure_s": goal.duration_s, "instrument_mode": action.kind,
                            "usable_fraction": exposure / action.duration_s, "predicted_snr": None, "science_completion": fraction,
                            "calibration_goal_id": goal.parameters.get("calibration_goal_id"),
                            "calibration_executed": calibration is not None if goal.parameters.get("flag_is_calibration_needed") else None,
                            "calibration_usable": calibration_ok if goal.parameters.get("flag_is_calibration_needed") else None,
                            "quality_flags": flags})
        return SyntheticDataset(name=f"single-dish-{twin.name}", scenario=twin.schedule.scenario.clone(),
                                schedule_hash=schedule_hash(twin.schedule), records=records, fidelity="proxy",
                                arrays={"goals": [{"goal_id": g.name, "priority": g.priority, "mode": g.kind,
                                                  "scientific_value": g.parameters.get("scientific_value"),
                                                  "urgency": g.parameters.get("urgency"),
                                                  "optional": g.optional, "scheduled": g.name in scheduled,
                                                  "high_priority": labels(g)['high_priority'],
                                                  "low_priority_too": g.parameters.get("low_priority_too", False),
                                                  "survey_id": g.parameters.get("survey_id"),
                                                  "required_exposure_s": g.duration_s} for g in goals.values()]},
                                provenance={"engine": self.spec.clone(), "seed": seed, "twin_success": twin.success,
                                            'observation_assessment': masks.assessment(twin.schedule, self.exposure_actions(twin.schedule), usable)})


class SingleDishScienceEngine:
    """Прозрачная completion оценка без суррогатного SNR или информации Фишера."""

    SCENARIOS = ("spacecraft",)

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "single_dish_completion", physical_information=False)

    IMPLEMENTATION_FILES = {'label_sources': '../label_sources.py', 'program_completion': 'spacecraft_programs.py',
                            'program_labels': '../../../scenarios/spacecraft/spacecraft_programs.py'}

    def infer(self, dataset):
        """Training §20: completion proxy остаётся fast_estimate даже после L3."""
        from mission_planner.plugins.science.label_sources import declare
        result = self._infer(dataset)
        programs.attach(result, {'goals': dataset.arrays['goals'], 'fractions': result.metrics['observation_completion']})
        return declare(result, dataset, producer='single_dish.completion', kind='fast_estimate')

    def _infer(self, dataset):
        """Показывать weighted completion и class completion с точным знаменателем."""
        records = {r["goal_id"]: r for r in dataset.records}
        goals = dataset.arrays["goals"]
        identifiers = [g['goal_id'] for g in goals]
        if (len(set(identifiers)) != len(identifiers) or len(records) != len(dataset.records)
                or set(records) - set(identifiers)):
            raise PlannerError('SCIENCE_DATA_INVALID', 'Нужна не более чем одна запись для каждой известной цели')
        for record in records.values():
            fraction, exposure = record['science_completion'], record['exposure_s']
            if (type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 <= fraction <= 1
                    or type(exposure) not in (int, float) or not math.isfinite(exposure) or exposure < 0):
                raise PlannerError('SCIENCE_DATA_INVALID', 'Нужны доля от 0 до 1 и конечная неотрицательная экспозиция')
        def component(key, *, completed=False):
            """Не подменять неизвестную научную ценность единицей или срочность нулём."""
            values = [goal.get(key) for goal in goals]
            if any(value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0) for value in values):
                raise PlannerError('SCIENCE_VALUE_INVALID', 'Научные компоненты должны быть конечными и неотрицательными', component=key)
            if any(value is None for value in values):
                return None
            return sum(value * (records.get(goal['goal_id'], {}).get('science_completion', 0.) if completed else 1.)
                       for goal, value in zip(goals, values))
        weight = component('priority')
        weighted = component('priority', completed=True)
        if weight is None:
            raise PlannerError('SCIENCE_VALUE_INVALID', 'Priority должен быть задан для каждой цели', component='priority')
        by_class = {}
        fractions = {g["goal_id"]: records.get(g["goal_id"], {}).get("science_completion", 0.) for g in goals}
        for mode in sorted({g["mode"] for g in goals}):
            selected = [g for g in goals if g["mode"] == mode]
            by_class[mode] = sum(records.get(g["goal_id"], {}).get("science_completion", 0.) for g in selected) / len(selected)
        surveys = {}
        for survey_id in sorted({g["survey_id"] for g in goals if g.get("survey_id")}):
            points = [g for g in goals if g.get("survey_id") == survey_id]
            completed = sum(fractions[g["goal_id"]] == 1 for g in points)
            surveys[survey_id] = {"completed_points": completed, "requested_points": len(points),
                                  "completion_fraction": completed / len(points)}
        mandatory = [g for g in goals if not g.get("optional", False)]
        too = [g for g in goals if g.get("low_priority_too", False)]
        statuses = {g["goal_id"]: ("COMPLETED" if fractions[g["goal_id"]] == 1 else
                                   "FAILED" if g.get("scheduled", False) else
                                   "SKIPPED" if g.get("optional", False) else "BLOCKED") for g in goals}
        # Скалярные проекции доступны общему L1 без знания классов этого прибора.
        components = {f"completion_by_class:{key}": value for key, value in by_class.items()}
        components.update({f"completion_by_survey:{key}": value['completion_fraction'] for key, value in surveys.items()})
        components['missed_mandatory_goals'] = sum(fractions[g['goal_id']] < 1 for g in mandatory)
        return ScienceEvaluation(name=f"completion-{dataset.name}", fidelity="proxy",
                                 metric_units={**{key: '1' for key in components}, "science_completion": "1", "scientific_value": "1",
                                               "requested_scientific_value": "1", "completed_urgency": "1", "requested_urgency": "1",
                                               "completed_priority": "1", "requested_priority": "1", "observation_completion": "1",
                                               "mandatory_completion_fraction": "1", "too_completion_fraction": "1",
                                               "too_skipped_count": "1", "completed_goals": "1", "requested_goals": "1",
                                               "predicted_snr": "1", "exposure_s": "s",
                                               "completion_by_survey": "1", "completion_by_class": "1"},
                                 metrics={**components, "science_completion": weighted / weight if weight else None,
                                          "scientific_value": component('scientific_value', completed=True),
                                          "requested_scientific_value": component('scientific_value'),
                                          "completed_urgency": component('urgency', completed=True),
                                          "requested_urgency": component('urgency'),
                                          "completed_priority": weighted, "requested_priority": weight,
                                          "observation_completion": fractions,
                                          "mandatory_completion_fraction": sum(fractions[g["goal_id"]] for g in mandatory) / len(mandatory) if mandatory else None,
                                          "too_completion_fraction": sum(fractions[g["goal_id"]] for g in too) / len(too) if too else None,
                                          "too_skipped_count": sum(not g.get("scheduled", False) for g in too),
                                          "completion_by_survey": surveys, "observation_status": statuses,
                                          "completed_goals": sum(r["science_completion"] == 1 for r in records.values()),
                                          "requested_goals": len(goals), "completion_by_class": by_class,
                                          "exposure_s": sum(r["exposure_s"] for r in records.values()),
                                          "predicted_snr": None, "fisher_information": None},
                                 applicability=["vision_spacecraft §27: exposure completion proxy",
                                                "Физическая source/instrument model не задана; SNR/Fisher не оценены"],
                                 provenance={"engine": self.spec.clone(), "schedule_hash": dataset.schedule_hash})
