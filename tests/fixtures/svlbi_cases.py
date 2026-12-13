"""Explicit synthetic L3 inputs with the complete external ARIADNA model."""
from copy import deepcopy
from planner.plugins.scheduler.checker import check_schedule
from tests.fixtures.ariadna_cases import scientific_intent
from planner.domain import Action, ScheduleCandidate, TwinRunResult, DynamicConstraintFeedback
from tests.fixtures.interferometry import demo_intent


def scientific_execution(station_count=1, scan_count=1):
    ground = scientific_intent().scenario
    intent = demo_intent(scan_count=scan_count)
    scene, config = intent.scenario, intent.scenario.config
    scene.epoch_utc = ground.epoch_utc
    scene.horizon_s += 40.
    scene.profile.observation, scene.profile.science = 'visibility', 'image'
    for goal in intent.goals.get_items():
        for window in goal.windows:
            window.set({'start_s': window.start_s + 20., 'end_s': window.end_s + 20.})
    for source in config['sources']:
        source.update(ra_rad=ground.config['sources'][0]['ra_rad'], dec_rad=ground.config['sources'][0]['dec_rad'])
    config['stations'] = config['stations'][:station_count]
    for station, original in zip(config['stations'], ground.config['stations'], strict=False):
        station['ecef_m'] = original['ecef_m']
        station['availability'] = [[0., scene.horizon_s]]
    model = deepcopy(ground.config['science']['delay_model'])
    model.pop('derivative_steps')
    parameters = list(model['stations'].values())
    model['stations'] = {station['station_id']: parameters[i] for i, station in enumerate(config['stations'])}
    model.update(orbit_frame='GCRS', orbit_max_gap_s=1., block_s=6., sample_s=1., degree=3)
    source_id = config['sources'][0]['source_id']
    config['science'] = dict(visibility_settings(source_id), delay_model=model)
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                      start_s=g.windows[0].start_s, duration_s=g.duration_s,
                      resources=g.resources, parameters=g.parameters) for g in intent.goals.get_items()]
    schedule = ScheduleCandidate(name='explicit-space-fixture', scenario=scene, goals=intent.goals, actions=actions)
    rows = [{'table': 'ephemeris', 'time_s': float(t), 'coord_x': 100000. + t * .1,
             'coord_y': 200000., 'coord_z': 50000., 'vel_x': .1, 'vel_y': 0., 'vel_z': 0.}
            for t in range(int(scene.horizon_s) + 1)]
    units = {'time_s': 's', **{f'coord_{a}': 'km' for a in 'xyz'}, **{f'vel_{a}': 'km/s' for a in 'xyz'}}
    return TwinRunResult(name='literal-L3-input', schedule=schedule, success=True, executed_actions=[a.clone() for a in actions],
        telemetry=rows, telemetry_units=units, fidelity='synthetic_contract_input',
        provenance={'source_kind': 'synthetic'}, feedback=DynamicConstraintFeedback(name='fixture'))


def scientific_plan(count=3):
    return check_schedule(scientific_execution(station_count=3, scan_count=count).schedule)


def visibility_settings(source_id):
    """Explicit synthetic instrument/sky inputs; the delay model is supplied separately."""
    return {'bands': {'GP3': {'frequency_hz': 100e9, 'bandwidth_hz': 1e9,
                         'coherence_time_s': 5., 'correlator_efficiency': .9}},
        'spacecraft_sefd_jy': {'GP3': 1000.}, 'calibration_covariance_jy2': None,
        'time_quadrature_order': 2, 'frequency_quadrature_order': 2,
        'reconstruction': {'ridge_precision_jy_minus2': 0., 'tolerance': 1e-10, 'max_iterations': 200},
        'dense_budget': {'max_visibilities': 64, 'max_operator_elements': 4096, 'max_covariance_elements': 16384},
        'sky_model': {'source_id': source_id, 'image_jy_per_pixel': [[0., 0., 0.], [0., 1., 0.], [0., 0., 0.]],
                      'pixel_direction_cosine': 1e-8, 'max_dense_pixels': 9,
                      'reference_frequency_hz': 100e9, 'spectral_index': 0.},
        'geometry': {'source_id': source_id, 'sample_interval_s': 5., 'max_samples': 64,
                     'beam_weighting': 'equal_samples',
                     'beam_grid': {'shape': [3, 3], 'pixel_direction_cosine': 1e-8, 'max_pixels': 9}}}

def sequence_plan(count=3):
    intent = demo_intent(scan_count=count)
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
        start_s=g.windows[0].start_s, duration_s=g.duration_s, resources=g.resources, parameters=g.parameters)
        for g in intent.goals.get_items()]
    return check_schedule(ScheduleCandidate(name="sequence", scenario=intent.scenario, goals=intent.goals, actions=actions))


def execution(schedule):
    scientific = 'delay_model' in schedule.scenario.config.get('science', {})
    grid = range(int(schedule.scenario.horizon_s) + 1) if scientific else (0., schedule.scenario.horizon_s)
    rows = [{"table": "ephemeris", "time_s": t, "coord_x": 100000. + t * .1, "coord_y": 200000., "coord_z": 50000.,
             "vel_x": .1, "vel_y": 0., "vel_z": 0.} for t in grid]
    return TwinRunResult(name="fixture", schedule=schedule, success=True, executed_actions=schedule.actions,
        telemetry=rows, telemetry_units={'time_s': 's', **{f'coord_{a}': 'km' for a in 'xyz'},
                                          **{f'vel_{a}': 'km/s' for a in 'xyz'}}, feedback=DynamicConstraintFeedback(name="fixture"))


def geometry_execution():
    schedule = scientific_plan(3)
    config = schedule.scenario.config
    source = config['science']['sky_model']['source_id']
    config['science'] = {'delay_model': deepcopy(config['science']['delay_model']), 'bands': {'GP3': {'frequency_hz': 100e9}}, 'geometry': {
        'source_id': source, 'sample_interval_s': 5., 'max_samples': 18,
        'beam_weighting': 'equal_samples',
        'beam_grid': {'shape': [3, 3], 'pixel_direction_cosine': 1e-8, 'max_pixels': 9}}}
    for station in config['stations']:
        station.pop('sefd_jy')
    schedule.scenario.profile.observation = 'uv_geometry'
    schedule.scenario.profile.science = 'uv_beam'
    result = execution(schedule)
    result.executed_actions = [a.clone() for a in schedule.actions]
    return result


__test__ = False
