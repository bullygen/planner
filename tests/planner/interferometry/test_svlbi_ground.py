"""КРСДБ §14: заданный каталог и 18 visibility; без сети и native SOAP."""

from copy import deepcopy

import pytest

from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
from tests.planner.fixtures.interferometry import catalogue_demo_intent, demo_intent
from planner.plugins.scheduler.spacecraft.interferometry_calibration import calibration_request
from planner.plugins.science.astrometry.ground_array import station_available, validate_ground_array
from tests.planner.interferometry.test_svlbi_sequence import execution
from tests.planner.interferometry.svlbi_cases import scientific_plan as plan


@pytest.mark.parametrize('field,value', [
    ('station_id', ''), ('ecef_m', [0., 0., 0.]), ('ecef_m', [1., 2.]),
    ('ecef_m', [True, 2., 3.]), ('ecef_m', [float('nan'), 2., 3.]),
    ('bands', []), ('bands', ['GP3', 'GP3']), ('bands', 'GP3'),
    ('sefd_jy', {}), ('sefd_jy', {'GP3': -1.}), ('sefd_jy', {'GP3': True}),
    ('sefd_jy', {'GP3': float('inf')}), ('availability', None),
    ('availability', [[2., 1.]]), ('availability', [[0., float('nan')]]),
    ('availability', [[False, 20.]]), ('availability', [[0.]]),
    ('unavailable', [[2., 2.]]), ('available', 'false'), ('enabled', 1),
    ('min_elevation_deg', float('nan')),
])
def test_invalid_ground_inputs_are_rejected(field, value):
    scenario = demo_intent(scan_count=3).scenario
    scenario.config['stations'][0][field] = value
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(scenario)


def test_array_identity_and_unique_station_ids_are_mandatory():
    scenario = demo_intent(scan_count=3).scenario
    before = scenario.to_dict()
    assert len(validate_ground_array(scenario)) == 3
    assert scenario.to_dict() == before
    scenario.config['stations'][1]['station_id'] = scenario.config['stations'][0]['station_id']
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(scenario)
    scenario = type(scenario).from_dict(before)
    scenario.config.pop('array_id')
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(scenario)


def test_availability_union_gaps_empty_windows_and_boundary_outages():
    station = demo_intent(scan_count=3).scenario.config['stations'][0]
    station['availability'] = [[10., 20.], [0., 5.], [4., 10.], [22., 30.]]
    before = deepcopy(station)
    assert station_available(station, 0., 20.)
    assert not station_available(station, 19., 23.)
    assert station == before
    station['unavailable'] = [[20., 22.]]
    assert station_available(station, 0., 20.) and station_available(station, 22., 30.)
    station['observation_unavailable'] = [[5., 6.]]
    assert not station_available(station, 0., 20.)
    assert station_available(station, 6., 20.)
    station['availability'] = []
    assert not station_available(station, 6., 20.)


@pytest.mark.parametrize('mutation', ['band', 'empty', 'science_gap', 'calibration_gap', 'disabled'])
def test_l4_excludes_station_unless_science_and_calibration_both_qualify(mutation):
    schedule = plan(3)
    station = schedule.scenario.config['stations'][0]
    first = next(a for a in schedule.actions if a.kind == 'science_scan')
    cal = next(a for a in schedule.actions if a.kind == 'calibration_scan')
    if mutation == 'band':
        # Численный SEFD GP3 остаётся: решает именно объявленная совместимость.
        station['bands'] = ['GP4']; station['sefd_jy']['GP4'] = 3000.
    elif mutation == 'empty':
        station['availability'] = []
    elif mutation == 'disabled':
        station['enabled'] = False
    else:
        action = first if mutation == 'science_gap' else cal
        station['availability'] = [[0., action.start_s + 1.], [action.start_s + 2., schedule.scenario.horizon_s]]
    data = VisibilityObservationEngine().generate(execution(schedule))
    remaining = [row for row in data.records if row['ground_station_id'] == station['station_id']]
    if mutation == 'science_gap':
        assert len(data.records) == 16 and len(remaining) == 4
        assert all(row['scan_id'] != first.name for row in remaining)
    else:
        assert len(data.records) == 12 and not remaining
    assert data.provenance['ground_array']['array_id'] == schedule.scenario.config['array_id']
    assert data.scenario.config['stations'] == schedule.scenario.config['stations']


def test_l2_does_not_infer_band_support_from_extra_sefd():
    intent = catalogue_demo_intent()
    station = intent.scenario.config['stations'][0]
    station['bands'] = ['GP4']; station['sefd_jy']['GP4'] = 3000.
    goal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    with pytest.raises(PlannerError, match='SVLBI_CALIBRATION_REQUEST_INVALID'):
        calibration_request(goal, intent.scenario)


def test_l2_and_l4_reject_unavailable_required_calibration_station():
    from tests.planner.interferometry.test_svlbi_calibration import planned
    schedule = planned()
    schedule.scenario.config['science'] = deepcopy(plan().scenario.config['science'])
    station = schedule.scenario.config['stations'][0]
    station['availability'] = []
    assert '1357_SVLBI_CALIBRATION_VISIBILITY' in {v.code for v in check_schedule(schedule).violations}
    with pytest.raises(PlannerError, match='SVLBI_SEQUENCE_INVALID'):
        VisibilityObservationEngine().generate(execution(schedule))


def test_production_requires_sources_before_image_or_geometry(monkeypatch):
    from planner.plugins.science import svlbi
    schedule = plan(3)
    schedule.scenario.sandbox = False
    monkeypatch.setattr(svlbi, 'image_grid', lambda *_: pytest.fail('Preflight must precede image arrays'))
    for station in schedule.scenario.config['stations']:
        station['provenance']['synthetic'] = False
    with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
        VisibilityObservationEngine().generate(execution(schedule))


@pytest.mark.parametrize('missing', [None, 'synthetic', 'coordinates', 'availability', 'sefd', 'bands'])
def test_production_provenance_contract_is_not_a_claim_of_measured_truth(missing):
    scenario = demo_intent(scan_count=3).scenario
    scenario.sandbox = False
    for station in scenario.config['stations']:
        # Только проверка формы паспорта. Эти строки не являются реальными измерениями.
        station['provenance'] = dict(synthetic=False, coordinates='fixture:position',
                                    availability='fixture:time', sefd='fixture:sensitivity', bands='fixture:receiver')
    if missing:
        scenario.config['stations'][0]['provenance'].pop(missing)
        with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
            validate_ground_array(scenario)
    else:
        assert len(validate_ground_array(scenario)) == 3


def test_relabelled_sandbox_dataset_cannot_receive_production_score():
    data = VisibilityObservationEngine().generate(execution(plan(3)))
    data.scenario.sandbox = False
    with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
        VisibilityScienceEngine().infer(data)
