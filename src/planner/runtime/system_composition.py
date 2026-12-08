"""Общие цели и единая временная сетка для нескольких физических исполнителей."""

from copy import deepcopy

from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
)
from planner.domain.objectives import objective_units
from planner.errors import PlannerError
from planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO
from planner.storage.local_project_store import digest
from planner.runtime.system_timing import request_windows


def compile_composed_system(planner, materialized, bound):
    """Подготовить локальные программы, но искать времена только одним общим L2.

    Поддерживаются атомарные наблюдения с независимой физикой исполнителей.
    Отдельные научные L4 не выдаются за совместную обработку их измерений.
    """
    from planner.runtime.system_programs import prepare_model_program
    from planner.runtime.system_requirements import (
        native_requirements, observation_optional, observation_parameters, project_requirements,
    )

    system = bound["system"]
    from planner.plugins.experiment.data_transport.system_links import transfer_links
    links = transfer_links(bound)
    objectives = system.get("objectives")
    allowed_sources = {"planning","science"} if "joint_science" in system else {"planning"}
    if not objectives or any(item.get("source") not in allowed_sources for item in objectives):
        raise PlannerError(
            "SYSTEM_OBJECTIVES_REQUIRED",
            "Задайте общие критерии расписания; объединение физических/научных показателей требует своего оценивателя",
        )
    inputs = bound["stateful_inputs"]
    records = {}
    support_goals = {}
    model_constraints = []
    quantum = None
    sandbox = False
    execution_owners = {
        row['component_id']: row['input_ref'] for row in bound['assignments']
        if row['stateful'] or row.get('state_owner_component_id') is not None
    }
    for mount in system['mounts']:
        owner = execution_owners.get(mount['instrument_id'])
        if owner is None or owner != execution_owners.get(mount['carrier_id']):
            raise PlannerError('SYSTEM_MOUNT_CROSS_MODEL_UNSUPPORTED',
                'Прибор и его носитель должны описываться одной физической моделью')
    for name in inputs:
        owned = {
            row["component_id"]
            for row in bound["assignments"]
            if row["input_ref"] == name and (row["stateful"] or row.get('state_owner_component_id') is not None)
        }
        local_system = deepcopy(system)
        local_system['mounts'] = [deepcopy(mount) for mount in system['mounts']
                                  if mount['instrument_id'] in owned]
        local_system["observations"] = []
        local_system['transfers'] = [deepcopy(row) for row in system['transfers']
                                     if name in (links[row['id']]['sender'], links[row['id']]['receiver'])]
        for observation in system["observations"]:
            participants = [item for item in observation["instrument_ids"] if item in owned]
            if participants:
                local_system["observations"].append({**deepcopy(observation), "instrument_ids": participants,
                                                    'optional': observation_optional(system, observation)})
        if 'constraints' in system:
            present = {row['id'] for row in [*local_system['observations'], *local_system['transfers']]}
            local_system['constraints'] = project_requirements(system, present)
        native = prepare_model_program(planner, materialized, bound, name, local_system)
        sandbox = sandbox or native.scenario.sandbox
        if native.scenario.profile.observation or native.scenario.profile.science:
            raise PlannerError(
                "SYSTEM_JOINT_SCIENCE_REQUIRED",
                "Нужен совместный научный канал; независимые L4 не объединяются автоматически",
            )
        if quantum is not None and native.scenario.time_quantum_s != quantum:
            raise PlannerError(
                "SYSTEM_PROGRAM_GRID_MISMATCH", "Для общего решателя нужны одинаковые сетки входов"
            )
        quantum = native.scenario.time_quantum_s
        mapping = native.provenance["system_program"]["observation_goals"]
        transfer_mapping = native.provenance['system_program']['transfer_goals']
        goals = {goal.name: goal for goal in native.goals.get_items()}
        if any(
            len(names) != 1 for names in [*mapping.values(), *transfer_mapping.values()]
        ):
            raise PlannerError(
                "SYSTEM_PROGRAM_PROJECTION", "Нужны атомарные наблюдения без неразмещённых служебных целей"
            )
        for observation in [*local_system["observations"], *local_system['transfers']]:
            goal = goals[{**mapping, **transfer_mapping}[observation["id"]][0]]
            if goal.duration_s != observation["duration_s"]:
                raise PlannerError(
                    "SYSTEM_PROGRAM_PROJECTION",
                    "Длительность локальной цели должна совпадать с общим наблюдением",
                )
        records[name] = {"intent": native.to_dict(), "observation_goals": deepcopy(mapping),
                         'transfer_goals': deepcopy(transfer_mapping)}
        local_support = {}
        for key in native.provenance['system_program']['support_goals']:
            goal = goals[key]
            common_id = f'{name}/{key}'
            if common_id in support_goals or any(common_id == row['id'] for row in [*system['observations'], *system['transfers']]):
                raise PlannerError('SYSTEM_PROGRAM_PROJECTION', 'Повторяется имя служебной цели', goal=common_id)
            actors = []
            for resource in goal.resources:
                matches = [r['component_id'] for r in bound['assignments'] if r['input_ref'] == name
                           and r['object_id'] in (resource, 'station:'+resource) and r['stateful']]
                if len(matches) != 1:
                    raise PlannerError('SYSTEM_PROGRAM_PROJECTION', 'Ресурсу служебной цели нужен однозначный носитель',
                                       input_ref=name, goal=key, resource=resource)
                actors.append(matches[0])
            common = goal.clone()
            common.name, common.resources = common_id, actors
            support_goals[common_id] = common
            local_support[common_id] = [key]
        if local_support:
            records[name]['support_goals'] = local_support
        native_to_world = {local: world for world, local_goals in
                           (mapping | transfer_mapping | local_support).items() for local in local_goals}
        world_rules = {rule['name'] for rule in local_system.get('constraints', [])}
        for rule in native.scenario.config.get('constraints', []):
            if rule['name'] in world_rules:
                continue
            expr = rule.get('expression', {})
            if rule.get('kind') != 'hard' or expr.get('kind') != 'precedence':
                continue
            projected = deepcopy(rule)
            projected['name'] = name + '/' + rule['name']
            for endpoint in ('before', 'after'):
                projected['expression'][endpoint] = native_to_world[expr[endpoint]]
            model_constraints.append(projected)
    goals = Goals(name="common-observations")
    for observation in system["observations"]:
        occupied = set(observation['instrument_ids'])
        for participant in observation["instrument_ids"]:
            matches = [
                row for row in bound["assignments"] if row["component_id"] == participant
                and (row["stateful"] or row.get('state_owner_component_id') is not None)
            ]
            if len(matches) != 1:
                raise PlannerError(
                    "SYSTEM_PARTICIPANT_UNSUPPORTED",
                    "Участнику нужен один исполнитель состояния",
                    component_id=participant,
                )
            if matches[0].get('state_owner_component_id') is not None:
                occupied.add(matches[0]['state_owner_component_id'])
        priorities = {record['intent']['goals']['items'][record['observation_goals'][observation['id']][0]]['priority']
                      for record in records.values() if observation['id'] in record['observation_goals']}
        if len(priorities) != 1:
            raise PlannerError('SYSTEM_PRIORITY_REQUIRED',
                'Входы моделей задают разные приоритеты; укажите общий приоритет наблюдения',
                observation_id=observation['id'])
        goals.add(
            ObservationGoal(
                name=observation["id"],
                kind="system_observation",
                target_id=observation["target_id"],
                resources=sorted(occupied),
                duration_s=observation["duration_s"],
                windows=request_windows(observation, selected=True),
                priority=priorities.pop(),
                optional=observation_optional(system, observation),
                parameters={**observation_parameters(observation),
                    **({'predicates': deepcopy(observation['predicates'])} if 'predicates' in observation else {})},
            )
        )
    for request in system['transfers']:
        link = links[request['id']]
        goals.add(ObservationGoal(name=request['id'], kind='system_transfer', target_id=link['receiver_component_id'],
            resources=[link['transmitter_component_id'], link['receiver_component_id']], duration_s=request['duration_s'],
            windows=request_windows(request, selected=True), optional=False))
    for support in support_goals.values():
        goals.add(support)
    resources = {key for goal in goals.get_items() for key in goal.resources}
    from planner.domain.program_origin import constraint_identities, goal_identities
    conditions = native_requirements(system, {goal.name: [goal.name] for goal in goals.get_items()}, sandbox=sandbox)
    conditions.extend(model_constraints)
    if len({rule['name'] for rule in conditions}) != len(conditions):
        raise PlannerError('SYSTEM_CONSTRAINT_DUPLICATE', 'Имена условий моделей и общего состава совпадают')
    stamp = {
        "system_name": bound["system_name"],
        "system_hash": bound["system_hash"],
        "binding_hash": materialized.provenance["binding_hash"],
        "observation_goals": {row["id"]: [row["id"]] for row in system["observations"]},
        "transfer_goals": {row['id']: [row['id']] for row in system['transfers']},
        "support_goals": list(support_goals),
        "input_refs": list(inputs),
        "goal_identities": goal_identities(goals),
    }
    scene = ScenarioSnapshot(
        name=system["system_id"] + "-models",
        scenario=SYSTEM_SCENARIO,
        epoch_utc=system["epoch_utc"],
        horizon_s=system["horizon_s"],
        time_quantum_s=quantum,
        frame="component_frames",
        seed=system.get("seed", 42),
        sandbox=sandbox,
        profile=EngineProfile(name="system", scheduler="system_gds", twin="system"),
        config={
            "system_programs": records,
            "system_programs_hash": digest(records),
            "system_goals_hash": digest(goals.to_dict()),
            "system_transfers": links,
            "system_transfers_hash": digest(links),
            "system_planning": deepcopy(system.get("planning", {})),
            "objectives": deepcopy(objectives),
            "constraints": conditions,
            "planning_metrics": {"action_kinds": ["system_observation"]},
            "concurrent_actions": {
                "resource_limits": {key: {"capacity": 1.0, "unit": "1"} for key in resources},
                "compatible_pairs": [["system_observation", "system_observation"],
                                     ["system_observation", "system_transfer"], ["system_transfer", "system_transfer"]],
            },
        },
    )
    if 'joint_science' in system:
        joint = system['joint_science']
        scene.config['science'] = deepcopy(joint['config'])
        scene.profile.observation = joint['observation']
        scene.profile.science = joint['science']
        for kind in ('observation', 'science'):
            planner.registry.resolve(kind, scene)
    if support_goals:
        kinds = sorted({g.kind for g in goals.get_items()})
        from itertools import combinations_with_replacement
        # Different native carriers may move concurrently; native L2/L3 still check each projected plan.
        scene.config['concurrent_actions']['compatible_pairs'] = [list(pair) for pair in combinations_with_replacement(kinds, 2)]
    state_conditions = [deepcopy(item) for record in records.values()
                        for goal in record['intent']['goals']['items'].values()
                        for item in goal.get('provenance', {}).get('system_state_conditions', [])]
    if state_conditions:
        stamp['state_conditions'] = state_conditions
    objective_units(scene)
    stamp['constraint_identities'] = constraint_identities(scene)
    scene.provenance["system_program"] = deepcopy(stamp)
    return ExperimentIntent(
        name=system["system_id"] + "-program",
        scenario=scene,
        goals=goals,
        seed=scene.seed,
        provenance={"system_program": deepcopy(stamp)},
    )
