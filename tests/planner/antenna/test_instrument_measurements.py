"""Declared receiver models over one real antenna execution, without a new L3."""

from copy import deepcopy

import numpy as np
import pytest

from planner import MissionPlanner
from planner.physics.instrumentation.radiometry import radiometer_sigma
from planner.plugins.experiment.system_bindings import bind_system
from planner.runtime.engines.functional_modules import Module, notebook_plugins
from planner.runtime.system.programs import compile_system_program
from tests.planner.antenna.test_instruments import instrument_system


def generate(execution, context):
    values = context.parameters
    assert execution.provenance['instrument_selection']['instrument_id'] in ('rx_a', 'rx_b')
    if values['true_flux_jy'] is None:
        return context.dataset(records=[], arrays={'reason': 'unknown_source', 'unit': 'Jy'}, fidelity='synthetic_radiometer')
    rng = np.random.default_rng(context.seed)
    rows = []
    for action in execution.executed_actions:
        context.check()
        sigma = radiometer_sigma(sefd_jy=values['sefd_jy'], bandwidth_hz=values['bandwidth_hz'],
            integration_s=action.duration_s, polarizations=1, efficiency=1.)
        rows.append({'action_id': action.name, 'sigma_jy': sigma,
                     'flux_jy': float(rng.normal(values['true_flux_jy'], sigma))})
    return context.dataset(records=rows, arrays={'unit': 'Jy'}, fidelity='synthetic_radiometer')


PARAMETERS = {'type': 'object', 'properties': {
    'true_flux_jy': {'type': ['number', 'null']}, 'sefd_jy': {'type': 'number', 'exclusiveMinimum': 0},
    'bandwidth_hz': {'type': 'number', 'exclusiveMinimum': 0}},
    'required': ['true_flux_jy', 'sefd_jy', 'bandwidth_hz'], 'additionalProperties': False}
DATA = {'type': 'object', 'properties': {'records': {'type': 'array', 'items': {
    'type': 'object', 'properties': {'action_id': {'type': 'string'}, 'sigma_jy': {'type': 'number'},
    'flux_jy': {'type': 'number'}}, 'required': ['action_id', 'sigma_jy', 'flux_jy'], 'additionalProperties': False}}},
    'required': ['records']}
MODEL = Module('test-receiver', 'L4.generate', generate, ('antennaarray',), parameters=PARAMETERS,
               data_schema=DATA, observation_kinds=('science_scan',), packages=('numpy',), instrument_selection=True)


def setup(*, unknown=False):
    models = {name: {'observation': MODEL.name, 'parameters': {
        'true_flux_jy': None if unknown and name == 'rx_b' else 2., 'sefd_jy': sefd, 'bandwidth_hz': 1e6}}
              for name, sefd in [('rx_a', 1000.), ('rx_b', 2000.)]}
    _source, system, project = instrument_system(models=models)
    planner = MissionPlanner(project, plugins=notebook_plugins(MODEL))
    program = compile_system_program(planner, bind_system(planner, system))
    execution = planner.simulate(planner.schedule(program))
    return planner, execution


def test_models_get_separate_parameters_and_keep_common_physical_provenance(monkeypatch):
    planner, execution = setup()
    before = deepcopy(execution.to_dict())
    monkeypatch.setattr(planner, 'simulate', lambda *args, **kwargs: pytest.fail('Do not repeat L3'))
    try:
        first = planner.run_task(execution, task='synthesize_instrument', instrument_id='rx_a', seed=17)
        second = planner.run_task(execution, task='synthesize_instrument', instrument_id='rx_b', seed=23)
        repeated = planner.run_task(execution, task='synthesize_instrument', instrument_id='rx_a', seed=17)
        assert first.records == repeated.records
        assert len(first.records) == len(second.records) == 1
        assert second.records[0]['sigma_jy'] == pytest.approx(first.records[0]['sigma_jy'] * 2)
        assert first.records[0]['flux_jy'] != second.records[0]['flux_jy']
        for product, identity in [(first, 'rx_a'), (second, 'rx_b')]:
            origin = product.provenance['instrument_measurement']
            assert origin['instrument_id'] == identity
            assert origin['source_execution_hash'] == execution.fingerprint()
            assert origin['physical_reexecution'] is False
            assert origin['executed_action_ids'] == [execution.executed_actions[0].name]
            assert origin['carrier_id'] == execution.executed_actions[0].resources[0]
            assert origin['definition_hash'] and origin['observation_implementation']
            assert product.scenario.profile.science == ''
            assert set(product.records[0]) == {'action_id', 'sigma_jy', 'flux_jy'}
        assert execution.to_dict() == before
    finally:
        planner.close()


def test_unknown_instrument_signal_does_not_turn_into_zero_measurement():
    planner, execution = setup(unknown=True)
    try:
        product = planner.run_task(execution, task='synthesize_instrument', instrument_id='rx_b', seed=2)
        assert product.records == [] and product.arrays['reason'] == 'unknown_source'
        assert product.provenance['instrument_measurement']['instrument_id'] == 'rx_b'
    finally:
        planner.close()


def test_changed_instrument_execution_is_rejected_before_generation(monkeypatch):
    planner, execution = setup()
    try:
        observer = planner.registry.get('observation', MODEL.name)
        monkeypatch.setattr(observer, 'generate', lambda *args, **kwargs: pytest.fail('Bad source reached model'))
        changed = execution.clone()
        changed.name = 'changed-input'
        changed.executed_actions[0].parameters['instrument_ids'] = ['rx_b']
        answer = planner.run_task(changed, task='synthesize_instrument', instrument_id='rx_a', seed=1, raise_on_error=False)
        assert not answer.ok and '0516_INSTRUMENT_EXECUTION_MISMATCH' in answer.error
    finally:
        planner.close()


def test_generic_observer_cannot_be_relabelled_as_instrument_model():
    from planner.errors import PlannerError
    from planner.plugins.science.instruments import SynthesizeInstrument
    source, _, project = instrument_system(models={'rx_a': {'observation': 'workflow_observation', 'parameters': {}}})
    with MissionPlanner(project) as planner, pytest.raises(PlannerError, match='INSTRUMENT_MODEL_UNSUPPORTED'):
        SynthesizeInstrument.validate_for_scenario(planner.registry, source.scenario, {'instrument_id': 'rx_a', 'seed': 1})


def test_declared_instrument_model_requires_verified_selector_before_call(monkeypatch):
    from planner.errors import PlannerError
    from planner.runtime.engines.science import run_science
    planner, execution = setup()
    try:
        observer = planner.registry.get('observation', MODEL.name)
        monkeypatch.setattr(observer, 'generate', lambda *args, **kwargs: pytest.fail('Unselected instrument reached model'))
        with pytest.raises(PlannerError, match='INSTRUMENT_CONTEXT_REQUIRED'):
            run_science(observer, 'generate', execution, seed=1)
    finally:
        planner.close()


def test_direct_generator_rejects_changed_instrument_parameters():
    from planner.errors import PlannerError
    from planner.plugins.science.instruments import instrument_execution, measurement_definition
    from planner.storage.local_project_store import digest
    planner, execution = setup()
    try:
        definition, model = measurement_definition(execution.schedule.scenario, 'rx_a')
        view = instrument_execution(execution, 'rx_a', model)
        view.provenance['instrument_selection'] = {'instrument_id': 'rx_a',
            'carrier_id': definition['carrier_id'], 'definition_hash': digest(definition)}
        view.schedule.scenario.config['module_parameters'][MODEL.name]['sefd_jy'] = 50.
        with pytest.raises(PlannerError, match='INSTRUMENT_CONTEXT_CHANGED'):
            planner.registry.get('observation', MODEL.name).generate(view, seed=1)
    finally:
        planner.close()


def test_instrument_measurements_select_the_saved_native_input_of_a_common_world(monkeypatch):
    from planner.domain import MissionProject
    from planner.plugins.experiment.composition import compose_experiment
    models = {name: {'observation': MODEL.name, 'parameters': {'true_flux_jy': 2., 'sefd_jy': 1000., 'bandwidth_hz': 1e6}}
              for name in ('rx_a', 'rx_b')}
    source, local, _ = instrument_system(models=models)
    project = MissionProject(name='common-instruments')
    components, mounts, bindings, instruments = [], [], [], []
    for label in ('a', 'b'):
        native = source.clone()
        native.name = 'network-' + label
        if label == 'b':
            native.scenario.config['stations'][0]['initial_state']['az_deg'] = 170.
        project.add_item(native)
        def identity(name, prefix=label):
            return 'sky' if name == 'sky' else prefix + '-' + name
        for row in local.data['components']:
            if label == 'a' or row['id'] != 'sky':
                components.append({**row, 'id': identity(row['id'])})
        mounts.extend({**row, 'instrument_id': identity(row['instrument_id']), 'carrier_id': identity(row['carrier_id'])}
                      for row in local.data['mounts'])
        bindings.extend({**row, 'component_id': identity(row['component_id']), 'input_ref': native.name}
                        for row in local.data['model_bindings'])
        instruments.extend(identity(name) for name in ('rx_a', 'rx_b'))
    world = compose_experiment('common-world', system_id='two-carriers', epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s, components=components, mounts=mounts, model_bindings=bindings,
        observations=[{'id': 'joint', 'target_id': 'sky', 'instrument_ids': instruments, 'window_s': [60., 110.], 'duration_s': 20.}],
        objectives=[{'name': 'exposure', 'source': 'planning', 'metric': 'scheduled_time_s', 'direction': 'max', 'unit': 's'}],
        planning={'max_checks': 8, 'iterations': 30, 'restarts': 1, 'repair_steps': 10})
    project.add_item(world)
    with MissionPlanner(project, plugins=notebook_plugins(MODEL)) as planner:
        result = planner.run_task(world, task='evaluate_experiment_system', repair_limit=0)
        assert result.feasible and result.twin.success
        monkeypatch.setattr(planner, 'simulate', lambda *args, **kwargs: pytest.fail('Do not repeat a native execution'))
        data = planner.run_task(result.twin, task='synthesize_instrument', input_ref='network-b', instrument_id='rx_b', seed=4)
        assert len(data.records) == 1
        assert data.provenance['instrument_measurement']['input_ref'] == 'network-b'
        assert data.provenance['instrument_measurement']['source_execution_hash'] == result.twin.fingerprint()
