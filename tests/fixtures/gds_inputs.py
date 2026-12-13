"""Synthetic scan goals, preferences and a movable block for GDS checks."""

from planner.domain import Action, BlockContract, Goals, ScheduleCandidate, TimeWindow
from planner.domain.hierarchy import configuration_hash, node_hash
from planner.domain.plans import freeze_selection, insert_block, intent_from_schedule
from planner.plugins.scheduler.checker import check_schedule
from tests.fixtures.antenna import demo_intent


def rule(kind='suitability', **fields):
    return {'name': 'prefer', 'kind': 'soft', 'approval_state': 'released', 'units': {'suitability': '1'},
            'expression': {'kind': kind, **fields}}


def intent(count=1):
    value = demo_intent(scan_count=count)
    value.decisions = {}
    value.scenario.horizon_s = 10.
    value.scenario.time_quantum_s = 1.
    value.scenario.config['scan_duration_range_s'] = [1., 10.]
    value.scenario.config['gds'] = {'iterations': 10, 'restarts': 3, 'repair_steps': 5}
    for goal in value.goals.get_items():
        goal.duration_s = 2.
        goal.windows = [TimeWindow(name='tiny', start_s=0., end_s=10.)]
    return value


def plan(value, starts):
    actions = [Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                      resources=goal.resources, duration_s=goal.duration_s, start_s=start, parameters=goal.parameters)
               for goal, start in zip(value.goals.get_items(), starts)]
    return ScheduleCandidate(name='tiny-plan', scenario=value.scenario, goals=value.goals, blocks=value.blocks, actions=actions)


def at(domain, start):
    return next(i for i, p in enumerate(domain) if not p.omitted and p.start == start)


def fixture(*, level='block', nested=False, scenario='antennaarray'):
    source = intent(2)
    source.scenario.horizon_s = 20.
    source.scenario.scenario = scenario
    if scenario == 'svlbi':
        # The common block fixture still supplies the explicit ground-array contract.
        source.scenario.config['array_id'] = 'literal-block-test-array'
        for station in source.scenario.config['stations']:
            station.update(bands=['GP3'], sefd_jy={'GP3': 2000.}, availability=[[0., 20.]])
    source.scenario.config['objectives'] = [
        {'name': 'begin', 'source': 'telemetry', 'metric': 'start_s', 'reduction': 'min', 'unit': 's', 'direction': 'min'},
        {'name': 'finish', 'source': 'telemetry', 'metric': 'end_s', 'reduction': 'max', 'unit': 's', 'direction': 'min'}]
    source.scenario.config['gds'] = {'iterations': 10, 'restarts': 1, 'repair_steps': 10}
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='all', start_s=0., end_s=20.)]
        if scenario != 'antennaarray':
            goal.kind='point'  # Общая служебная операция; это не сокращённая научная цепочка КРСДБ.
    checked = check_schedule(plan(source, [0., 3.]))
    assert checked.status == 'FEASIBLE'
    contract = BlockContract(name='contract', validated_config_hashes=[configuration_hash(source.scenario)],
        start_windows=[TimeWindow(name='early', start_s=0., end_s=14.)])
    block = freeze_selection(checked, [a.name for a in checked.actions], name='template', contract=contract)
    block.level = level
    if nested:
        child = block.clone(); child.level='routine'; child.name='child'; child.offset_s=1.
        child.provenance['content_hash']=node_hash(child)
        block.children, block.actions, block.goals = [child], [], None
    block.provenance['content_hash'] = node_hash(block)
    empty = ScheduleCandidate(name='empty', scenario=source.scenario, goals=Goals(name='empty-goals'))
    placed = insert_block(empty, block, 1., {}, name='placed', placement_id='B')
    return intent_from_schedule(placed, name='search', seed=17)
