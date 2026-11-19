"""КРСДБ §21: 18 заданных samples/3×3 beam, с полным native ARIADNA; без SOAP и длительных миссий."""

from copy import deepcopy
from tests.app.interferometry.test_svlbi_sequence import execution
from tests.app.interferometry.svlbi_cases import scientific_plan as plan


def geometry_execution():
    schedule = plan(3)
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


def test_public_msb_roundtrip_and_plots_need_no_scenario_specific_operation(tmp_path):
    import runpy
    from planner import MissionPlanner
    from planner.storage.local_project_store import ProjectStore
    from aps_app.adapters.web.plots import render_plot
    from planner.plugins.science.visibility_views import provide_visibility_plot
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('geometry'), artifact_store=store, run_directory=tmp_path/'run')
    source = geometry_execution()
    before = source.to_dict()
    example = runpy.run_path('tutorials/scenarios/08_svlbi_geometry.py')['geometry_from_execution']
    dataset, result = example(planner, source, geometry=source.schedule.scenario.config['science']['geometry'])
    assert source.to_dict() == before
    assert result.fidelity == dataset.fidelity == 'geometry_only'
    assert provide_visibility_plot(result, 'image') is None
    assert render_plot(result, 'uv').startswith(b'\x89PNG')
    assert render_plot(result, 'beam').startswith(b'\x89PNG')
    store.save(planner.project.name, planner.project)
    restored = store.open(planner.project.name).get_item(result.name)
    assert restored.to_dict() == result.to_dict()
