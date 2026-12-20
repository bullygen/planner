"""Public inputs, units and the shared prepare operation used in the scenario programs."""
import pytest
from astropy import units as u

from tests.fixtures.observing_system import observing_system


def test_prepare_uses_the_same_program_as_explicit_model_binding():
    planner, _, system = observing_system()
    with planner:
        bound = planner.run_task(system, task='bind_experiment_system')
        expected = planner.run_task(bound, task='compile_experiment_system')
        assert planner.prepare(system).to_dict() == expected.to_dict()
        assert planner.operation_catalogue.descriptor('prepare').result_types == (type(expected),)


def test_world_reads_the_mount_and_accepts_astropy_exposure():
    from planner import World

    planner, intent, _ = observing_system()
    station = intent.scenario.config['stations'][0]['station_id']
    from planner.plugins.experiment.antenna.instruments import attach_observing_instrument
    feed = 'first-receiver'
    intent = attach_observing_instrument(intent, instrument_id=feed, carrier_id=station, title='Receiver',
        position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.],
        observation_contract={'available': True, 'unavailable': [], 'exclusive_resources': ['front-end']})
    instruments = intent.scenario.config['system_instruments']
    source = intent.scenario.config['sources'][0]['source_id']
    with planner:
        world = World('observation', title='Observation', model=intent)
        carrier = world.station(station)
        receiver = world.mount(feed, on=carrier)
        target = world.source(source)
        world.observe(target, with_instrument=receiver, exposure=4000 * u.ms, name='line')
        with pytest.raises(u.UnitConversionError, match='s'):
            world.observe(target, with_instrument=receiver, exposure=4 * u.m, name='invalid')
        data = world.build().data
        assert data['observations'] == [dict(id='line', target_id=source, instrument_ids=[feed], duration_s=4)]
        assert data['mounts'] == [{'carrier_id': station, 'instrument_id': feed, **instruments[feed]['mount']}]

        from planner.world_source import render_world, read_world_source
        models = {intent.name: intent.to_dict()}
        product = world.build().to_dict()
        rendered = render_world(product, models, explicit_models=True)
        code = rendered['source_text']
        assert f"world.place(instrument={feed!r})" in code
        assert read_world_source(code, product, models)['world'] == product

        draft = World.draft('layout', inputs={'items': models})
        placed = draft.place(station=station)
        installed = draft.place(instrument=feed)
        assert placed.world is installed.world is draft
        assert installed.model is placed.model is draft.project.get_item(intent.name)
        assert draft.observations == []
        with pytest.raises(ValueError, match='SYSTEM_BINDING_OBJECT_MISSING'):
            world.mount(feed, on=placed, name='elsewhere')
        assert draft.definition['mounts'] == data['mounts']
        draft.place(station=station, name='alias')
        draft.place(instrument=feed, name='mounted', on='alias')
        assert draft.definition['mounts'][1]['carrier_id'] == 'alias'
        other = intent.scenario.config['stations'][1]['station_id']
        draft.place(station=other)
        with pytest.raises(ValueError, match='SYSTEM_BINDING_OBJECT_MISSING'):
            draft.place(instrument=feed, name='wrong', on=other)
        second = dict(intent.to_dict(), name='second')
        draft.model(**second)
        with pytest.raises(ValueError, match='SYSTEM_INSTRUMENT_INVALID'):
            draft.place(instrument=feed, model_name='second', on=station)
        assert len(draft.definition['mounts']) == 2

        del product['data']['mounts'][0]['carrier_id']
        unfinished = render_world(product, models, explicit_models=True, partial=True)
        assert 'world.mount(' in unfinished['source_text']


def test_receiver_uses_jansky_and_keeps_reference_identity():
    from planner.domain import ObservationGoal
    from planner.presets.radiometer import Radiometer

    receiver = Radiometer('GP3', sefd=1 * u.kJy)
    model = receiver.measurement('signal', reference_target='blank', spectrum=True)
    records = {row['parameter_id']: row for row in model['parameter_registry']['parameters']}
    assert records['sefd']['value'] == pytest.approx(1000.) and records['sefd']['unit'] == 'Jy'
    on_a, on_b, off = (ObservationGoal(name=name, kind='point', target_id=name, duration_s=4., resources=['receiver']) for name in ('on-a', 'on-b', 'off'))
    receiver.spectrum(model, on=[on_a, on_b], reference=off)
    assert model['on_off_pairs'] == [
        dict(on_goal='on-a', off_goal='off', band='GP3'), dict(on_goal='on-b', off_goal='off', band='GP3')]


def test_training_profile_expands_to_the_previous_cpu_configuration():
    from planner.plugins.training.graph_transformer.learning.optimization import optimization_configuration

    config = optimization_configuration({'profile': 'small-cpu', 'seed': 42, 'max_training_steps': 48,
                                         'max_validation_steps': 32}, [])
    assert config['seed'] == 42 and config['max_training_steps'] == 48
    assert config['architecture']['hidden_size'] == 64 and config['cpu_threads'] == 1
    assert config['stages'][1] == {'name': 'simulator_value_training', 'epochs': 1}
    assert config['optimizer']['name'] == 'adamw' and config['optimizer']['foreach'] is False


def test_mounted_radiometer_edits_sefd_and_assigns_separate_reference_exposures():
    from runpy import run_path
    from planner import World

    source = run_path('tutorials/scenarios/S02/variants.py')['make_variant'](wheel_dumps=False).get_item('spacecraft-demo')
    world = World('comparison', title='Сравнение опор', model=source)
    receiver = world.mount('radiometer', on=world.spacecraft())
    receiver.sefd = 2 * u.kJy
    target = world.source('synthetic-point')
    reference = world.source('reference-direction')
    first = world.observe(target, with_instrument=receiver, exposure=4 * u.s, name='point-0')
    second = world.observe(target, with_instrument=receiver, exposure=4 * u.s, name='point-1')
    off = world.observe(reference, with_instrument=receiver, exposure=4 * u.s, name='point-2')
    independent = world.observe(reference, with_instrument=receiver, exposure=4 * u.s, name='second-off')
    receiver.spectrum(on=[first, second], reference=off)
    receiver.configure(mode='spectrum', on=[second], reference=independent)
    model = source.scenario.config['science']['radiometer']
    assert [row['off_goal'] for row in model['on_off_pairs']] == ['point-2', 'second-off']
    assert receiver.sefd.to_value(u.Jy) == pytest.approx(2000)
    assert next(row['value'] for row in model['parameter_registry']['parameters']
                if row['parameter_id'] == 'sefd') == pytest.approx(2000)


def test_external_receiver_uses_its_own_mode_and_rejects_another_instruments_reference():
    from planner import World
    from planner.errors import PlannerError
    from tests.planner.antenna.test_instruments import instrument_system

    source, _, _ = instrument_system(models={'rx_a': {'observation': 'contrast', 'parameters': {'gain': 2.}}})
    config = source.scenario.config
    world = World('comparison', title='Сравнение', model=source)
    station = world.station(config['stations'][0]['station_id'])
    target = world.source(config['sources'][0]['source_id'])
    receiver = world.mount('rx_a', on=station, name='feed')
    other = world.mount('rx_b', on=station)
    first, second, off, foreign = (
        world.observe(target, with_instrument=instrument, exposure=4 * u.s, name=name)
        for name, instrument in [('first', receiver), ('second', receiver), ('off', receiver), ('foreign', other)])
    receiver.configure(mode='difference', on=[first, second], reference=off)
    model = config['system_instruments']['rx_a']['measurement_model']
    expected = dict(mode='difference', on=['first', 'second'], reference='off', gain=2.)
    assert model == dict(observation='contrast', parameters=expected)
    for wrong in [foreign, first, 'absent']:
        with pytest.raises(PlannerError):
            receiver.configure(mode='difference', on=[first], reference=wrong)
    assert model['parameters'] == expected
