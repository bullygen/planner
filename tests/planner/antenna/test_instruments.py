"""Several declared detectors use one antenna history, with explicit constraints."""

from copy import deepcopy

import pytest

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.antenna.instruments import (
    attach_observing_instrument,
    check_instrument_interval,
)
from planner.plugins.experiment.antenna.system_inputs import describe_antenna_input
from planner.plugins.experiment.composition import compose_experiment
from planner.plugins.experiment.system_bindings import bind_system
from planner.runtime.system_programs import compile_system_program
from tests.planner.fixtures.antenna import demo_intent


def instrument_system(*, models=None, unavailable=()):
    source = demo_intent(scan_count=1)
    source.name = 'physical-input'
    source.scenario.config['stations'] = source.scenario.config['stations'][:1]
    source.scenario.config['minimum_stations_per_science_scan'] = 1
    carrier = source.scenario.config['stations'][0]['station_id']
    target = source.scenario.config['sources'][0]['source_id']
    for name in ('rx_a', 'rx_b'):
        source = attach_observing_instrument(source, instrument_id=name, title=name, carrier_id=carrier,
            position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.],
            observation_contract={'available': True, 'unavailable': list(unavailable) if name == 'rx_b' else [],
                                  'exclusive_resources': []},
            measurement_model=(models or {}).get(name))
    system = compose_experiment('world', system_id='observatory', epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=[{'id': 'dish', 'title': 'Носитель', 'kind': 'antenna', 'roles': ['carrier']},
                    {'id': 'sky', 'title': 'Источник', 'kind': 'source', 'roles': ['target']},
                    *[{'id': name, 'title': name, 'kind': 'receiver', 'roles': ['instrument']} for name in ('rx_a', 'rx_b')]],
        mounts=[{'instrument_id': name, 'carrier_id': 'dish', 'position_m': [0., 0., 0.],
                 'quaternion_wxyz': [1., 0., 0., 0.]} for name in ('rx_a', 'rx_b')],
        model_bindings=[{'component_id': 'dish', 'input_ref': source.name, 'object_id': 'station:' + carrier},
                        {'component_id': 'sky', 'input_ref': source.name, 'object_id': 'source:' + target},
                        *[{'component_id': name, 'input_ref': source.name, 'object_id': 'instrument:' + name}
                          for name in ('rx_a', 'rx_b')]],
        observations=[{'id': 'shared-exposure', 'target_id': 'sky', 'instrument_ids': ['rx_a', 'rx_b'],
                       'window_s': [60., 110.], 'duration_s': 20.}])
    project = MissionProject(name='two-instruments')
    project.add_item(source)
    project.add_item(system)
    return source, system, project


def test_instruments_are_distinct_but_share_one_state_and_one_physical_exposure():
    source, system, project = instrument_system()
    description = describe_antenna_input(source)
    bodies = [row for row in description['objects'] if row['stateful']]
    devices = [row for row in description['objects'] if row['roles'] == ['instrument']]
    assert len(bodies) == 1 and bodies[0]['roles'] == ['carrier']
    assert len(devices) == 2 and all(row['state_owner_id'] == bodies[0]['id'] for row in devices)
    before = source.to_dict()
    with MissionPlanner(project) as planner:
        bound = bind_system(planner, system)
        assert bound.data['stateful_inputs'] == [source.name]
        program = compile_system_program(planner, bound)
        goal, = program.goals.get_items()
        assert goal.resources == [source.scenario.config['stations'][0]['station_id']]
        assert goal.parameters['instrument_ids'] == ['rx_a', 'rx_b']
        plan = planner.schedule(program)
        execution = planner.simulate(plan)
        assert execution.success
        assert len(execution.executed_actions) == len(execution.telemetry) == len(execution.final_state) == 1
        assert execution.executed_actions[0].parameters['instrument_ids'] == ['rx_a', 'rx_b']
    assert source.to_dict() == before


def test_l2_respects_instrument_outage_without_creating_a_second_drive():
    _source, system, project = instrument_system(unavailable=[[60., 75.]])
    with MissionPlanner(project) as planner:
        program = compile_system_program(planner, bind_system(planner, system))
        plan = planner.schedule(program)
        science = [action for action in plan.actions if action.kind == 'science_scan']
        assert len(science) == 1 and science[0].start_s >= 75.
        assert planner.simulate(plan).success
        from planner.plugins.twin.antenna.antennaarray import antenna_trace
        altered = plan.clone()
        action = next(action for action in altered.actions if action.kind == 'science_scan')
        action.start_s = 60.
        violations, _, _, executed = antenna_trace(altered)
        assert any(item.code == '0524_INSTRUMENT_UNAVAILABLE' for item in violations)
        assert not executed


def test_unknown_availability_and_conflicting_shared_resource_are_explicit():
    source, _, _ = instrument_system()
    carrier = source.scenario.config['stations'][0]['station_id']
    source.scenario.config['system_instruments']['rx_a']['observation_contract']['available'] = None
    with pytest.raises(PlannerError, match='INSTRUMENT_AVAILABILITY_UNKNOWN'):
        check_instrument_interval(source.scenario, {'instrument_ids': ['rx_a']}, [carrier], 60., 80.)
    for item in source.scenario.config['system_instruments'].values():
        item['observation_contract'].update(available=True, exclusive_resources=['shared-switch'])
    with pytest.raises(PlannerError, match='SYSTEM_INSTRUMENT_RESOURCE_CONFLICT'):
        check_instrument_interval(source.scenario, {'instrument_ids': ['rx_a', 'rx_b']}, [carrier], 60., 80.)


def test_missing_mount_or_duplicate_identity_is_not_accepted():
    source, system, project = instrument_system()
    system.data['mounts'] = system.data['mounts'][:1]
    with MissionPlanner(project) as planner, pytest.raises(PlannerError, match='EXPERIMENT_SYSTEM_INVALID'):
        compile_system_program(planner, bind_system(planner, system))
    original = deepcopy(source.to_dict())
    with pytest.raises(PlannerError, match='SYSTEM_INSTRUMENT_DUPLICATE'):
        attach_observing_instrument(source, instrument_id='rx_a', title='same', carrier_id='synthetic-0',
            position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.], observation_contract={})
    assert source.to_dict() == original


def test_no_measurement_model_is_never_replaced_with_the_global_science_profile():
    _source, system, project = instrument_system()
    with MissionPlanner(project) as planner:
        program = compile_system_program(planner, bind_system(planner, system))
        execution = planner.simulate(planner.schedule(program))
        answer = planner.run_task(execution, task='synthesize_instrument', instrument_id='rx_a', seed=3, raise_on_error=False)
        assert not answer.ok and '0520_INSTRUMENT_MODEL_REQUIRED' in answer.error


def test_instrument_resources_are_local_to_their_carrier():
    source = demo_intent(scan_count=1)
    carriers = [row['station_id'] for row in source.scenario.config['stations'][:2]]
    for name, carrier in zip(('a', 'b'), carriers, strict=True):
        source = attach_observing_instrument(source, instrument_id=name, title=name, carrier_id=carrier,
            position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.],
            observation_contract={'available': True, 'unavailable': [], 'exclusive_resources': ['feed']})
    check_instrument_interval(source.scenario, {'instrument_ids': ['a', 'b']}, carriers, 60., 80.)
