"""Spacecraft: происхождение готовых строк, без генератора/solver/L3/L4."""

from copy import deepcopy

import pytest

from mission_planner.domain import DataProduct, EngineProfile, PlanEvaluation, ScenarioSnapshot, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.scenarios.spacecraft.spacecraft import goals_from_catalogue
from mission_planner.scenarios.spacecraft.spacecraft_catalogue import FORMAT
from mission_planner.scenarios.spacecraft.spacecraft_catalogue import catalogue_rows
from mission_planner.scenarios.spacecraft.spacecraft_catalogue import schema
from mission_planner.scenarios.spacecraft.spacecraft_catalogue_identity import KEY
from mission_planner.scenarios.spacecraft.spacecraft_catalogue_identity import catalogue_identity
from mission_planner.scenarios.spacecraft.spacecraft_catalogue_identity import catalogue_report
from mission_planner.scenarios.spacecraft.spacecraft_report import spacecraft_plan_report


@pytest.fixture(autouse=True)
def no_generator(monkeypatch):
    """Любая случайная генерация каталога считается ошибкой этой проверки."""
    import mission_planner.scenarios.spacecraft.spacecraft as factory
    monkeypatch.setattr(factory, 'generate_catalogue', lambda **kwargs: pytest.fail('Генератор запрещён'))


def product():
    """Минимальный размер формата — 20; все поля буквальные и заранее известны."""
    rows = [{'id': f's{index}', 'ra_rad': 0., 'dec_rad': 0., 'frame': 'ICRF', 'program': 'point',
             'required_exposure_s': 1200., 'priority': 1., 'is_too': index < 4,
             'scientific_value': 1., 'urgency': 0., 'enabled': True,
             'provenance': {'fixture': True}, 'duration_range_s': [1200., 3600.]} for index in range(20)]
    return DataProduct(name='catalogue', format_id=FORMAT, data_schema=schema(stored=True), data={
        'schema_version': FORMAT, 'seed': 0,
        'configuration': {'schema_version': 'spacecraft-catalogue-1.0', 'seed': 0, 'n_sources': 20,
                          'ecliptic_pole_exclusion_deg': 10., 'too_fraction': .2, 'time_quantum_s': 60.},
        'sources': rows, 'survey_blocks': [], 'calibration_catalogue_ref': None,
        'content_fields': ['sources', 'survey_blocks']})


def schedule(catalogue, source_id='s0'):
    """Фабрика компилирует одну заданную цель; наведение не симулируется."""
    contract = {'roll_rad': 0., 'pointing_tolerance_rad': 1e-4, 'partial_science_allowed': False,
        'instrument': {'name': 'fixture', 'provenance': {'fixture': True}, 'exclusive_resources': ['receiver'],
                       'additional_power_w': 0., 'bands': [], 'recording_streams': []}}
    goals = goals_from_catalogue(catalogue, 3600., source_ids=[source_id], contracts={source_id: contract},
        orientation={'telescope_axis_body': [1., 0., 0.], 'reference_axis_body': [0., 0., 1.]})
    scene = ScenarioSnapshot(name='context', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=3600., time_quantum_s=60., profile=EngineProfile(name='unused'),
        config={'sources': catalogue_rows(catalogue)})
    return ScheduleCandidate(name='plan', scenario=scene, goals=goals)


def test_catalogue_subset_keeps_full_version_through_goal_snapshot_and_report():
    catalogue = product(); before = catalogue.to_dict()
    plan = schedule(catalogue)
    identity = catalogue_identity(catalogue)
    assert len(plan.goals.get_items()) == 1
    assert plan.goals.get('observe-s0').provenance[KEY]['reference'] == identity['reference']
    restored = ScheduleCandidate.from_dict(plan.to_dict())
    evaluation = PlanEvaluation(name='evaluation', schedule=restored, feasible=False)
    report = spacecraft_plan_report(evaluation)
    assert report['catalogue_ref'] == identity['reference']
    metadata = report['run_metadata']['catalogue']
    assert metadata['status'] == 'bound' and metadata['source_projection_verified']
    assert metadata['versions'][0]['source_ids'] == ['s0'] and not metadata['unbound_goal_ids']
    assert catalogue.to_dict() == before


def test_identity_survives_storage_name_and_payload_placement(tmp_path, monkeypatch):
    from mission_planner.storage.local_project_store import ProjectStore
    from mission_planner.storage.payloads import externalize, hydrate
    from mission_planner.app.manipulator import MissionPlanner
    store = ProjectStore(tmp_path); project = store.create('bound-catalogue')
    catalogue = product(); expected = catalogue_identity(catalogue)['reference']
    catalogue.name = 'renamed-object'
    stored = externalize(catalogue, store, project.name, threshold_bytes=0)
    assert not stored.data['sources']
    assert catalogue_identity(stored)['reference'] == expected
    restored = hydrate(stored, store, project.name)
    evaluation = PlanEvaluation(name='evaluation', schedule=schedule(restored), feasible=False)
    project.add_item(evaluation); project.add_item(stored); store.save(project.name, project)
    reopened = store.open(project.name)
    monkeypatch.setattr(store, 'read_artifact', lambda *args, **kwargs: pytest.fail('Отчёт не читает CAS'))
    planner = MissionPlanner(reopened, artifact_store=store)
    before = reopened.fingerprint()
    report = planner.run_task(reopened.get_item('evaluation'), task='spacecraft_report')
    assert report['catalogue_ref'] == expected
    assert report['run_metadata']['catalogue']['versions'][0]['object_names'] == ['renamed-object']
    assert reopened.fingerprint() == before


@pytest.mark.parametrize('change', ['coordinate', 'remove', 'duplicate', 'hash', 'declaration', 'rows_type'])
def test_changed_or_missing_source_is_rejected(change):
    plan = schedule(product())
    rows = plan.scenario.config['sources']
    if change == 'coordinate': rows[0]['ra_rad'] = .25
    elif change == 'remove': rows.pop(0)
    elif change == 'duplicate': rows.append(deepcopy(rows[0]))
    elif change == 'hash': plan.goals.get('observe-s0').provenance[KEY]['content_sha256'] = 'broken'
    elif change == 'declaration': plan.scenario.config['catalogue_ref'] = 'another-catalogue'
    else: plan.scenario.config['sources'] = None
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        catalogue_report(plan)


def test_two_versions_with_same_name_and_unbound_goals_are_not_one_catalogue():
    first = product(); second = product()
    second.data['sources'][1]['priority'] = 2.
    plan = schedule(first); another = schedule(second, 's1')
    plan.goals.add(another.goals.get('observe-s1'))
    plan.scenario.config['sources'][1] = another.scenario.config['sources'][1]
    reference, metadata = catalogue_report(plan)
    assert reference is None and metadata['status'] == 'multiple_catalogues'
    assert len(metadata['versions']) == 2
    plan = schedule(first)
    unbound = plan.goals.get('observe-s0').clone(); unbound.name = 'manual'
    unbound.provenance = {}; plan.goals.add(unbound)
    reference, metadata = catalogue_report(plan)
    assert reference == catalogue_identity(first)['reference']
    assert metadata['status'] == 'partial_binding' and metadata['unbound_goal_ids'] == ['manual']


@pytest.mark.parametrize('selection', [[], ['missing'], ['s0', 's0'], [False], 's0'])
def test_bad_selection_fails_before_observation_compilation(selection):
    with pytest.raises(PlannerError, match='CATALOGUE_SELECTION_INVALID'):
        goals_from_catalogue(product(), 3600., source_ids=selection, contracts={}, orientation={})


def test_public_task_builds_new_intent_without_changing_template_or_running_engines(monkeypatch):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import ExperimentIntent, MissionProject
    from mission_planner.scenarios.spacecraft.spacecraft_catalogue import CreateCatalogueIntent
    from mission_planner.app.extensions import ApplicationPlugin
    catalogue = product(); old = schedule(catalogue)
    template = ExperimentIntent(name='template', scenario=old.scenario, goals=old.goals,
                                decisions={'old': 'not-transferred'}, seed=17)
    project = MissionProject(name='project'); project.add_item(template); project.add_item(catalogue)
    planner = MissionPlanner(project, plugins=(ApplicationPlugin(name='catalogue', tasks=(CreateCatalogueIntent,)),))
    monkeypatch.setattr(planner.registry, 'resolve', lambda *args, **kwargs: pytest.fail('Движок запрещён'))
    original = template.to_dict()
    intent = planner.run_task(catalogue, task='create_catalogue_intent', template_name='template', source_ids=['s1'],
        contracts={'s1': {'roll_rad': 0., 'pointing_tolerance_rad': 1e-4, 'partial_science_allowed': False,
            'instrument': {'name': 'fixture', 'provenance': {'fixture': True}, 'exclusive_resources': ['receiver'],
                           'additional_power_w': 0., 'bands': [], 'recording_streams': []}}},
        orientation={'telescope_axis_body': [1., 0., 0.], 'reference_axis_body': [0., 0., 1.]}, optional=False)
    assert intent is project.get_item(intent.name) and template.to_dict() == original
    assert [goal.name for goal in intent.goals.get_items()] == ['observe-s1']
    assert not intent.goals.get('observe-s1').optional and intent.seed == 17
    assert intent.decisions == {} and not intent.blocks
    assert intent.scenario.config['catalogue_ref'] == catalogue_identity(catalogue)['reference']
    assert 'create_catalogue_intent' not in planner.describe_operations()
    assert planner.get_catalogue()['tasks']['create_catalogue_intent']['execution_kind'] == 'worker'


@pytest.mark.parametrize('attributes', [{}, {'template_name': False},
    {'template_name': 'template', 'contracts': {}, 'orientation': {}, 'optional': 'false'},
    {'template_name': 'template', 'contracts': {}, 'orientation': {}, 'unknown': 1}])
def test_task_rejects_bad_attributes_before_project_lookup(attributes):
    from mission_planner.scenarios.spacecraft.spacecraft_catalogue import CreateCatalogueIntent
    with pytest.raises(PlannerError, match='CATALOGUE_CONFIG'):
        CreateCatalogueIntent(None).run_dataproduct(product(), attributes)


def test_nonfinite_catalogue_content_has_a_controlled_error():
    plan = schedule(product())
    plan.scenario.config['sources'][0]['ra_rad'] = float('nan')
    with pytest.raises(PlannerError, match='DATA_CONTENT_INVALID'):
        catalogue_report(plan)
