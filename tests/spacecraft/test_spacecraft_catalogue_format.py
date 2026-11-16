"""§§2–3/31 на двадцати синтетических строках; без миссии, обучения и сети."""

from collections import Counter
from inspect import signature, Parameter
import math

import erfa
import numpy as np
import pytest

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.plugins.science.spacecraft.catalogue_inputs import goals_from_catalogue
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import FORMAT
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import ExportScienceCatalogue
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import GenerateScienceCatalogue
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import catalogue_rows
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import generate_science_catalogue
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import require_catalogue


def test_small_catalogue_preserves_format_coordinates_modes_and_saved_exposures():
    assert signature(generate_science_catalogue).parameters['count'].default is Parameter.empty
    configuration = {'count': 20, 'exclusion_radius_deg': 10., 'too_fraction': .2, 'time_quantum_s': 60.,
        'modes': ['point'] * 16 + ['scan_bkna'] * 2 + ['scan_spacecraft', 'spectral_survey'],
        'duration_ranges_s': {'point': [1200., 3600.], 'scan_bkna': [3601., 7200.], 'scan_spacecraft': [3601., 7200.]}}
    product = generate_science_catalogue(**configuration, seed=42)
    assert product.to_dict() == generate_science_catalogue(**configuration, seed=42).to_dict()
    assert product.data != generate_science_catalogue(**configuration, seed=43).data
    assert type(product) is DataProduct and product.format_id == FORMAT
    data = DataProduct.from_dict(product.to_dict()).data
    assert data['schema_version'] == FORMAT and data['seed'] == 42
    assert data['survey_blocks'] == [] and data['calibration_catalogue_ref'] is None
    assert Counter(row['program'] for row in data['sources']) == {'point': 16, 'scan_bkna': 2, 'scan_spacecraft': 1, 'spectral_survey': 1}
    assert sum(row['is_too'] for row in data['sources']) == 4
    pole = np.array([0., -math.sin(erfa.obl06(2451545., 0.)), math.cos(erfa.obl06(2451545., 0.))])
    for row in data['sources']:
        assert abs(unit_direction(row['ra_rad'],row['dec_rad']) @ pole) <= math.cos(math.radians(10))
        duration = row['required_exposure_s']
        if row['program'] == 'spectral_survey':
            assert duration is None
        else:
            assert duration % 60 == 0
            assert 1200 <= duration <= 3600 if row['program'] == 'point' else duration > 3600
    original = product.to_dict()
    rows = catalogue_rows(product)
    point = next(row for row in rows if row['mode'] == 'point')
    contract = {'roll_rad': 0., 'pointing_tolerance_rad': 1e-4, 'partial_science_allowed': False,
        'instrument': {'name': 'test', 'provenance': {'synthetic': True}, 'exclusive_resources': ['receiver'],
                       'additional_power_w': 0., 'bands': [], 'recording_streams': []}}
    goal = goals_from_catalogue([point],7200.,contracts={point['source_id']:contract},
        orientation={'telescope_axis_body':[1.,0.,0.], 'reference_axis_body':[0.,0.,1.]},seed=99).get_items()[0]
    assert goal.duration_s == point['required_exposure_s']  # Новый seed L2 не меняет сохранённую экспозицию.
    assert product.to_dict() == original


def test_data_schema_edit_does_not_bypass_catalogue_consumer_checks():
    product = generate_science_catalogue(count=20)
    product.data_schema = {}
    product.data['sources'][0]['ra_rad'] = float('nan')
    with pytest.raises(PlannerError, match='DATA_CONTENT_INVALID'):
        catalogue_rows(product)
    product = generate_science_catalogue(count=20)
    product.data['sources'][0]['id'] = product.data['sources'][1]['id']
    with pytest.raises(PlannerError, match='DATA_CONTENT_INVALID'):
        require_catalogue(product)


def test_generation_and_export_use_existing_msb_run_task_only():
    plugin = ApplicationPlugin(name='catalogue-only', tasks=(GenerateScienceCatalogue, ExportScienceCatalogue))
    project = MissionProject(name='catalogue')
    scene = ScenarioSnapshot(name='input', scenario='spacecraft', horizon_s=7200., time_quantum_s=60., epoch_utc='2026-01-01T00:00:00Z',profile=EngineProfile(name='unused'))
    intent = ExperimentIntent(name='input', scenario=scene, goals=Goals(name='goals'), seed=7)
    project.add_item(intent)
    planner = MissionPlanner(project, plugins=(plugin,))
    product = planner.run_task(intent, task='generate_science_catalogue', count=20)
    assert product.data['seed'] == 7 and planner.project.get_item(product.name) is product
    exported = planner.run_task(product, task='export_science_catalogue')
    assert exported == {key:value for key,value in product.data.items() if key != 'content_fields'}
    from jsonschema import Draft202012Validator
    from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import schema
    Draft202012Validator(schema()).validate(exported)
    exported['sources'].clear()
    assert len(product.data['sources']) == 20
    assert planner.registry.engines == {}
    assert 'generate_science_catalogue' not in planner.describe_operations()
    assert planner.get_catalogue()['tasks']['export_science_catalogue']['read_only']


@pytest.mark.parametrize('kwargs', [{'seed': True}, {'seed': -1}, {'time_quantum_s': float('nan')}, {'time_quantum_s': 10000., 'duration_ranges_s': {'point': [2., 3.]}}, {'calibration_catalogue_ref': ''}])
def test_invalid_generation_configuration_is_rejected(kwargs):
    with pytest.raises(PlannerError, match='CATALOGUE_CONFIG'):
        generate_science_catalogue(count=20, **kwargs)


def test_catalogue_sources_are_externalized_and_exported_without_losing_content(tmp_path):
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    project = store.create('catalogue')
    product = generate_science_catalogue(count=20)
    plugin = ApplicationPlugin(name='catalogue-only', tasks=(ExportScienceCatalogue,))
    planner = MissionPlanner(project,plugins=(plugin,),artifact_store=store,payload_threshold_bytes=0)
    from mission_planner.app.results import keep_result
    stored = keep_result(planner,product,namespace='catalogue')
    assert stored.data['sources'] == [] and stored.data['payload_refs']['sources']['sha256']
    result = planner.run_task(stored,task='export_science_catalogue')
    assert result['sources'] == product.data['sources'] and 'payload_refs' not in result
    assert stored.data['sources'] == []


def test_catalogue_does_not_choose_experiments_or_exposures_for_the_user():
    source = generate_science_catalogue(count=1)
    assert source.data['sources'][0]['required_exposure_s'] is None
    assert not source.data['sources'][0]['is_too']
    explicit = generate_science_catalogue(count=2, modes=['point', 'spectral_survey'],
        duration_ranges_s={'point': [3., 3.], 'spectral_survey': [7., 7.]})
    assert [row['required_exposure_s'] for row in explicit.data['sources']] == [3., 7.]
