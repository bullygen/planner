"""Совместный допуск одного расписания по реальным моделям его исполнителей.

Физические уравнения принадлежат выбранным L3. Здесь нет независимого поиска
локальных планов и нет суммирования независимых научных оценок.
"""

from copy import deepcopy
from typing import ClassVar

from planner.runtime.implementation import engine_spec
from planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation
from planner.errors import error_code
from planner.domain.dynamics import checked_twin_result
from planner.domain.plans import require_checked, schedule_hash
from planner.plugins.experiment.system_runtime import (
    SYSTEM_SCENARIO,
    model_programs,
    project_schedule,
    transfer_program,
    validate_system_goals,
)
from planner.plugins.scheduler.checker import check_schedule
from planner.ports.execution_measurements import measured_engine_adapter
from planner.ports.runtime_budget import check_budget


class SystemTwin:
    """Одна программа, отдельные состояния объектов и общий признак выполненного наблюдения."""

    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_FILES: ClassVar = {"projection": "../experiment/system_runtime.py",
        'ground_drive_limits': '../experiment/antenna/system_transfers.py',
        'spacecraft_pointing': 'spacecraft/spacecraft_transition.py',
        'spacecraft_duration': '../scheduler/spacecraft/spacecraft_callbacks.py',
        'checker': '../scheduler/checker.py',
        'formulas': '../../domain/formula_constraints.py',
        'expressions': '../../domain/expressions.py',
        'precedence_contract': '../../domain/precedence.py',
        'preference_contract': '../../domain/preferences.py',
        'observation_conditions': '../../domain/observation_conditions.py',
        'spacecraft_predicates': '../scheduler/spacecraft/spacecraft_predicates.py',
        'transfers': '../experiment/data_transport/system_transfers.py',
        'receiver_admission': '../experiment/data_transport/reception.py',
        'delivery_receipt': '../science/spacecraft/spacecraft_delivery.py',
        'science_identity': '../../domain/science.py',
        'content_identity': '../../domain/content.py',
        'fragment_coverage': '../../physics/data_transport/coverage.py'}

    def __init__(self, registry, context=None):
        from planner.ports.execution_context import engine_context
        self.context = engine_context(context) if context is not None else None
        self.registry = self.context.registry if self.context is not None else registry
        self.spec = engine_spec(
            type(self),
            "twin",
            "system",
            description="Совместное исполнение общей программы",
            planning_prefix=False,
        )

    @staticmethod
    def candidate_checks():
        from planner.plugins.twin.spacecraft.soap_twin import candidate_sequences
        return candidate_sequences()

    def earliest_observations(self, scenario, precedences):
        return self.preparation_limits(scenario, precedences)[0]

    def terminal_radio_contacts(self, scene, receiver):
        """Find terminal radio actions that preserve the station's earlier directions.

        Native SOAP leaves these commands out of the body's maneuver sequence.
        For a fixed simulation horizon they leave the spacecraft ephemeris unchanged.
        The ground drive uses that ephemeris and only its preceding actions.
        """
        from inspect import unwrap
        from planner.plugins.twin.antenna.antennaarray import AntennaTwin
        from planner.plugins.twin.spacecraft.soap_twin import SoapTwin

        programs = model_programs(scene)
        if receiver not in programs:
            return set()
        ground = programs[receiver][0].scenario
        drive = unwrap(self.registry.resolve('twin', ground))
        if type(drive) is not AntennaTwin or drive.trajectories or 'antenna_execution' in ground.config:
            return set()
        contacts = set()
        for name, link in transfer_program(scene).items():
            if link['receiver'] != receiver or link['sender'] not in programs:
                continue
            native, mapping = programs[link['sender']]
            if native.scenario.scenario != 'spacecraft':
                continue
            twin = unwrap(self.registry.resolve('twin', native.scenario))
            if type(twin) is not SoapTwin or not twin._owns_simulator:
                continue
            commands = [native.goals.items[local] for local in mapping[name]]
            if commands and all(command.parameters.get('soap') == {'kind':'none'}
                                and 'spacecraft' not in command.resources for command in commands):
                contacts.add(name)
        return contacts

    def preparation_limits(self, scenario, precedences):
        """Measure drive readiness and collect the operations that share a ground station."""
        from planner.plugins.experiment.antenna.system_transfers import station_limits
        import gds
        from types import SimpleNamespace
        from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
        from planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary

        dependencies = [(rule['expression']['before'], rule['expression']['after']) for rule in precedences]
        lower, station_groups = {}, []
        for native, mapping in model_programs(scenario).values():
            if native.scenario.scenario == 'antennaarray':
                driver = self.registry.resolve('twin', native.scenario)
                for earliest, settle, operations in station_limits(native, mapping, driver, dependencies):
                    station_groups.append((settle, operations))
                    for name in operations:
                        lower[name] = max(lower.get(name, 0.), earliest)
                continue
            if native.scenario.scenario != 'spacecraft' or native.scenario.profile.twin != 'soap':
                continue
            goals = native.goals.get_items()
            by_local = {local:common for common, names in mapping.items() for local in names}
            primary = {by_local[g.name] for g in goals if not auxiliary(g)}
            after_science = {after for before, after in dependencies if before in primary}
            if any(by_local[g.name] not in after_science for g in goals if auxiliary(g)):
                continue  # An earlier auxiliary operation may change the initial conditions.
            candidates = [(i,g) for i,g in enumerate(goals) if by_local[g.name] in primary - after_science]
            if not candidates or any(not g.parameters.get('target_quaternion_wxyz') for _,g in candidates):
                continue
            callbacks = SpacecraftCallbacks(native.scenario, goals, self.registry.resolve('twin', native.scenario))
            times = []
            for index, _ in candidates:
                motion = callbacks.transition(SimpleNamespace(after=index, start_seconds=0., state=[0.], context=()))
                if motion.status != gds.DurationStatus.FEASIBLE:
                    break  # Only a measured duration can bound the physical domain.
                times.append(motion.seconds)
            else:
                earliest = min(times)
                for name in primary:
                    lower[name] = max(lower.get(name, 0.), earliest)
        return lower, station_groups

    @measured_engine_adapter("l3_simulator_calls")
    def recheck_full_plan(self, schedule, seed=42):
        return self._run(schedule, seed=seed, keep=False)

    @measured_engine_adapter("l3_simulator_calls")
    def simulate_nominal(self, schedule, seed=42):
        require_checked(schedule)
        return self._run(schedule, seed=seed, keep=True)

    @measured_engine_adapter("l3_simulator_calls")
    def _simulate_component(self, local, *, seed, keep, inputs=None):
        """Считать каждый реальный вызов, в том числе внешней модели без измерителя."""
        check_budget()
        if keep and self.context is not None and self.context.has_dispatch:
            from planner.storage.local_project_store import digest
            references = {}
            saved = {item.name: item for item in self.context.project.get_items()}
            for port, value in (inputs or {}).items():
                if value.name in saved:
                    existing = self.context.materialize(saved[value.name])
                    if digest(existing.data) != digest(value.data) or digest(existing.provenance) != digest(value.provenance):
                        from planner.errors import PlannerError
                        raise PlannerError('SYSTEM_RUNTIME_INPUT_CONFLICT', 'Имя расчётного входа занято другими данными')
                else:
                    self.context.project.add_item(value.clone())
                references[port] = value.name
            result = self.context.simulate(local, seed=seed, **({'inputs': references} if references else {}))
            return self.context.materialize(result)
        twin = self.registry.resolve("twin", local.scenario)
        from planner.runtime.runtime_inputs import bind_inputs, check_inputs
        twin, identities = bind_inputs(twin, inputs or {})
        expected = schedule_hash(local)
        result = twin.simulate_nominal(local, seed=seed)
        check_inputs(inputs or {}, identities)
        return checked_twin_result(result, local, expected_hash=expected)

    def _run(self, schedule, *, seed, keep):
        validate_system_goals(schedule.scenario, schedule.goals)
        programs = model_programs(schedule.scenario)
        links = transfer_program(schedule.scenario)
        projected, reverses, model_controls = {}, {}, {}
        for name, (native, mapping) in programs.items():
            local, reverse = project_schedule(schedule, native, mapping)
            checked = check_schedule(local, dynamics=False)
            transition = local.scenario.config.get("transition")
            if (checked.status == "FEASIBLE" and local.scenario.scenario == "spacecraft"
                    and isinstance(transition, dict) and "duration_grid_s" not in transition):
                from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import complete_projected_pointing
                controls, error = complete_projected_pointing(local, self.registry.resolve("twin", local.scenario))
                if error is not None:
                    checked.status, checked.checked_hash, checked.violations = "INFEASIBLE", None, [error]
                elif controls:
                    from planner.domain.program_origin import record_program_result
                    model_controls[name] = controls
                    checked = record_program_result(native, check_schedule(local, dynamics=False))
            projected[name], reverses[name] = checked, reverse
        coupled, blocked, transfer_reports = {}, {}, {}
        if links:
            from planner.plugins.experiment.data_transport.system_transfers import run_transfers
            coupled, blocked, transfer_reports = run_transfers(programs, projected, links, self._simulate_component, keep=keep)
        errors, states, completed, receipts, model_seeds = [], {}, {}, {}, {}
        condition_assessments = {}
        required = {action.goal_id: [] for action in schedule.actions}
        for name, (native, mapping) in programs.items():
            check_budget()
            local, reverse = projected[name], reverses[name]
            for common in mapping:
                if common in required:
                    required[common].append((name, mapping[common][0]))
            if local.status != "FEASIBLE" or name in blocked:
                result = None
                local_errors = blocked.get(name, local.violations)
                completed[name] = set()
                states[name] = None
            else:
                model_seeds[name] = native.seed
                result = coupled[name] if name in coupled else self._simulate_component(local, seed=native.seed, keep=keep)
                if keep and self.context is not None and self.context.has_dispatch:
                    from planner.domain.science import science_identity
                    receipts[name] = {"name": result.name, "schedule_hash": schedule_hash(local),
                                      "result_hash": science_identity(result)}
                states[name] = deepcopy(result.final_state)
                if result.provenance.get('condition_assessment'):
                    condition_assessments[name] = deepcopy(result.provenance['condition_assessment'])
                planned = {action.goal_id: action for action in local.actions}
                completed[name] = {
                    action.goal_id for action in result.executed_actions
                    if action.goal_id in planned
                    and action.start_s == planned[action.goal_id].start_s
                    and action.duration_s == planned[action.goal_id].duration_s
                    and action.kind == planned[action.goal_id].kind
                    and action.target_id == planned[action.goal_id].target_id
                    and set(action.resources) == set(planned[action.goal_id].resources)
                    and len(action.resources) == len(planned[action.goal_id].resources)
                }
                local_errors = result.feedback.violations
                if not result.success and not local_errors:
                    local_errors = [
                        Violation(
                            name="unconfirmed",
                            code="1410_SYSTEM_MODEL_UNCONFIRMED",
                            message="Исполнитель не подтвердил свою программу",
                            severity="unknown",
                        )
                    ]
            for error in local_errors:
                actions = sorted(
                    {reverse[identity] for identity in error.activity_ids if identity in reverse}
                )
                if not actions:
                    actions = sorted(mapping)
                errors.append(
                    Violation(
                        name=f"model-{len(errors)}",
                        code=error.code,
                        message=f"{name}: {error.message}",
                        activity_ids=actions,
                        time_range=list(error.time_range),
                        observed=deepcopy(error.observed),
                        limit=deepcopy(error.limit),
                        severity=error.severity,
                        causal_tags=[f"model:{name}", *error.causal_tags],
                    )
                )
        for transfer, report in transfer_reports.items():
            sender = links[transfer]['sender']
            if report['status'] == 'DELIVERED':
                completed[sender].update(programs[sender][1][transfer])
            else:
                errors.append(Violation(name='delivery-' + transfer, code=error_code('SYSTEM_DELIVERY_' + report['status']),
                    message='Передача не подтвердила доставку всех указанных данных к сроку',
                    activity_ids=[transfer], observed=deepcopy(report),
                    severity='unknown' if report['status'] == 'UNKNOWN' else 'hard'))
        executed = [
            action.clone()
            for action in schedule.actions
            if required[action.goal_id]
            and all(goal in completed[name] for name, goal in required[action.goal_id])
        ]
        if len(executed) != len(schedule.actions) and not errors:
            errors.append(
                Violation(
                    name="incomplete",
                    code="1392_SYSTEM_EXECUTION_INCOMPLETE",
                    message="Не все участники подтвердили общие действия",
                    severity="unknown",
                )
            )
        return TwinRunResult(
            name="system-execution",
            schedule=schedule.clone(),
            success=not errors,
            executed_actions=executed,
            final_state={"models": states, **({'transfers': transfer_reports} if links else {})},
            feedback=DynamicConstraintFeedback(name="system-feedback", violations=errors),
            provenance={
                "engine": self.spec.to_dict(),
                "seed": seed,
                "model_seeds": model_seeds,
                "model_results": receipts,
                **({"model_controls": model_controls} if model_controls else {}),
                **({'condition_assessments': condition_assessments} if condition_assessments else {}),
                "scope": "common schedule, component model execution",
            },
            fidelity="component_models",
            applicability=[
                "Начала и длительности общих наблюдений едины для всех участников",
                "Физические состояния рассчитывают выбранные модели; обмен между ними задан явными связями программы",
                "Совместный научный L4 не рассчитывается",
                *( ["Передача: геометрическое сопровождение, допуск потока и FIFO по явно заданным часам; RF-бюджет не вычисляется"] if links else []),
            ],
        )
