"""L4 spacecraft: Single Dish completion по явно разрешённому proxy-контракту.

vision_spacecraft §27 допускает exposure/required_exposure при отсутствии
модели источника и прибора. SNR, Fisher information и физическая точность в этом
случае не вычисляются. Антенная сеть и КРСДБ используют другие L4 engines.
"""

from planner.ports.schema import finite_number
from planner.runtime.engines.implementation import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.science.spacecraft.coverage import masks
from planner.plugins.science.spacecraft.spacecraft_observations import programs
from planner.plugins.scheduler.spacecraft.program import labels as program


class SingleDishObservationEngine:
    """Только подтверждённые L3 экспозиции попадают в observation records."""

    DOMAINS = ("spacecraft",)
    IMPLEMENTATION_FILES = {'observation_masks': 'coverage/masks.py', 'program_completion': 'spacecraft_observations/programs.py',
                            'calibration_catalogue': '../../../physics/astrometry/calibration.py',
                            'interval_coverage': '../../../physics/data_transport/coverage.py',
                            'program_labels': '../../scheduler/spacecraft/program/labels.py'}
    observation_assessment = staticmethod(masks.data_assessment)

    def __init__(self):
        self.spec = engine_spec(type(self), "observation", "single_dish", physical_source_model=False,
                                observation_assessment=True, hardware_data_masks=True, fault_models=[*masks.KINDS, 'ground_station_unavailable'])

    exposure_actions = program.exposure_actions

    @staticmethod
    def _exposures(twin):
        """Исполненные действия и интервалы по полосам с учётом потерь и калибровок."""
        program.validate(twin.schedule.snapshot, twin.schedule.goals.get_items())
        from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_violations
        calibration_errors = calibration_violations(twin.schedule)
        invalid_calibration = {name for error in calibration_errors for name in error.activity_ids}
        executed = {a.goal_id: a for a in twin.executed_actions}
        losses = masks.execution_losses(twin)
        goals = twin.schedule.goals.get_all()
        for action in twin.executed_actions:
            goal = goals.get(action.goal_id)
            if goal is None or not goal.parameters.get('produces_observations'):
                continue
            calibration = executed.get(goal.parameters.get('calibration_goal_id'))
            bands = action.parameters.get('bands') or [None]
            calibration_ok = True
            by_band = []
            for band in bands:
                calibrated = not goal.parameters.get('flag_is_calibration_needed') or (
                    calibration is not None and action.name not in invalid_calibration
                    and masks.complete(twin.schedule, calibration, band, losses=losses))
                calibration_ok = calibration_ok and calibrated
                usable_band = masks.usable_intervals(twin.schedule, action, band, losses=losses) if calibrated else []
                by_band.append({'band': band, 'intervals_s': usable_band})
            intervals = masks.intersect(row['intervals_s'] for row in by_band)
            exposure = masks.duration(intervals)
            yield action, goal, by_band, programs.completion(goal, exposure), intervals, exposure, calibration, calibration_ok

    def generate(self, twin, seed=42):
        """Сводка экспозиций без оценки SNR и физической точности."""
        goals = program.observation_goals(twin.schedule.goals.get_items())
        scheduled = {a.goal_id for a in twin.schedule.actions}
        records, usable = [], {}
        for action, goal, by_band, fraction, intervals, exposure, calibration, calibration_ok in self._exposures(twin):
            usable[action.name] = intervals
            flags = ["exposure_proxy", "source_instrument_model_unavailable"]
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
        return SyntheticDataset(name=f"single-dish-{twin.name}", snapshot=twin.schedule.snapshot.clone(),
                                schedule_hash=schedule_hash(twin.schedule), records=records, fidelity="proxy",
                                arrays={"goals": [{"goal_id": g.name, "priority": g.priority, "mode": g.kind,
                                                  "scientific_value": g.parameters.get("scientific_value"),
                                                  "urgency": g.parameters.get("urgency"),
                                                  "optional": g.optional, "scheduled": g.name in scheduled,
                                                  "high_priority": program.labels(g)['high_priority'],
                                                  "low_priority_too": g.parameters.get("low_priority_too", False),
                                                  "survey_id": g.parameters.get("survey_id"),
                                                  "required_exposure_s": g.duration_s} for g in goals.values()]},
                                provenance={"engine": self.spec.clone(), "seed": seed, "twin_success": twin.success,
                                            'observation_assessment': masks.assessment(twin.schedule, self.exposure_actions(twin.schedule), usable)})


class SingleDishScienceEngine:
    """Прозрачная completion оценка без суррогатного SNR или информации Фишера."""

    DOMAINS = ("spacecraft",)

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "single_dish_completion", physical_information=False)

    IMPLEMENTATION_FILES = {'label_sources': '../label_sources.py', 'program_completion': 'spacecraft_observations/programs.py',
                            'program_labels': '../../scheduler/spacecraft/program/labels.py'}

    def infer(self, dataset):
        """Training §20: completion proxy остаётся fast_estimate даже после L3."""
        from planner.plugins.science.label_sources import declare
        records = {r["goal_id"]: r for r in dataset.records}
        goals = dataset.arrays["goals"]
        identifiers = [g['goal_id'] for g in goals]
        if len(records) != len(dataset.records) or not records.keys() <= set(identifiers):
            raise PlannerError('SCIENCE_DATA_INVALID', 'Нужна не более чем одна запись для каждой известной цели')
        if any(not finite_number(r['exposure_s']) or r['exposure_s'] < 0 for r in records.values()):
            raise PlannerError('SCIENCE_DATA_INVALID', 'Нужна конечная неотрицательная экспозиция')
        fractions = {name: records[name]['science_completion'] if name in records else 0. for name in identifiers}
        report = programs.summarize(goals, fractions)

        def component(key):
            """Не подменять неизвестную научную ценность единицей или срочность нулём."""
            values = [goal.get(key) for goal in goals]
            if any(value is not None and (not finite_number(value) or value < 0) for value in values):
                raise PlannerError('SCIENCE_VALUE_INVALID', 'Научные компоненты должны быть конечными и неотрицательными', component=key)
            if any(value is None for value in values):
                return None, None
            return sum(value * 1. for value in values), sum(value * fractions[g['goal_id']] for g, value in zip(goals, values))

        weight, weighted = component('priority')
        if weight is None:
            raise PlannerError('SCIENCE_VALUE_INVALID', 'Priority должен быть задан для каждой цели', component='priority')
        requested_science, science = component('scientific_value')
        requested_urgency, urgency = component('urgency')
        by_class = {}
        for mode in sorted({g["mode"] for g in goals}):
            selected = [g for g in goals if g["mode"] == mode]
            by_class[mode] = sum(fractions[g["goal_id"]] for g in selected) / len(selected)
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
        metrics = {**components, "science_completion": weighted / weight if weight else None,
            "scientific_value": science, "requested_scientific_value": requested_science,
            "completed_urgency": urgency, "requested_urgency": requested_urgency,
            "completed_priority": weighted, "requested_priority": weight, "observation_completion": fractions,
            "mandatory_completion_fraction": sum(fractions[g["goal_id"]] for g in mandatory) / len(mandatory) if mandatory else None,
            "too_completion_fraction": sum(fractions[g["goal_id"]] for g in too) / len(too) if too else None,
            "too_skipped_count": sum(not g.get("scheduled", False) for g in too),
            "completion_by_survey": surveys, "observation_status": statuses,
            "completed_goals": sum(r["science_completion"] == 1 for r in records.values()),
            "requested_goals": len(goals), "completion_by_class": by_class,
            "exposure_s": sum(r["exposure_s"] for r in records.values()),
            "predicted_snr": None, "fisher_information": None, **report['metrics']}
        units = {key: 's' if key == 'exposure_s' else '1' for key in metrics
                 if key not in ('observation_status', 'fisher_information')}
        result = ScienceEvaluation(name=f"completion-{dataset.name}", fidelity="proxy", metrics=metrics, metric_units=units,
            applicability=["vision_spacecraft §27: exposure completion proxy",
                           "Физическая source/instrument model не задана; SNR/Fisher не оценены"],
            provenance={"engine": self.spec.clone(), "schedule_hash": dataset.schedule_hash,
                        "program_completion": report['provenance']})
        return declare(result, dataset, producer='single_dish.completion', kind='fast_estimate')
