"""КРСДБ §14: заданный каталог и 18 visibility; без сети и native SOAP."""

from copy import deepcopy

import pytest

from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
from tests.fixtures.interferometry import catalogue_demo_intent, demo_intent
from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_request
from planner.plugins.science.astrometry.ground_array import station_available, validate_ground_array
from tests.fixtures.svlbi_cases import execution
from tests.fixtures.svlbi_cases import scientific_plan as plan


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
    snapshot = demo_intent(scan_count=3).snapshot
    snapshot.config['stations'][0][field] = value
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(snapshot)


def test_array_identity_and_unique_station_ids_are_mandatory():
    snapshot = demo_intent(scan_count=3).snapshot
    before = snapshot.to_dict()
    assert len(validate_ground_array(snapshot)) == 3
    assert snapshot.to_dict() == before
    snapshot.config['stations'][1]['station_id'] = snapshot.config['stations'][0]['station_id']
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(snapshot)
    snapshot = type(snapshot).from_dict(before)
    snapshot.config.pop('array_id')
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(snapshot)


def test_availability_union_gaps_empty_windows_and_boundary_outages():
    station = demo_intent(scan_count=3).snapshot.config['stations'][0]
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
    station = schedule.snapshot.config['stations'][0]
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
        station['availability'] = [[0., action.start_s + 1.], [action.start_s + 2., schedule.snapshot.horizon_s]]
    data = VisibilityObservationEngine().generate(execution(schedule))
    remaining = [row for row in data.records if row['ground_station_id'] == station['station_id']]
    if mutation == 'science_gap':
        assert len(data.records) == 16 and len(remaining) == 4
        assert all(row['scan_id'] != first.name for row in remaining)
    else:
        assert len(data.records) == 12 and not remaining
    assert data.provenance['ground_array']['array_id'] == schedule.snapshot.config['array_id']
    assert data.snapshot.config['stations'] == schedule.snapshot.config['stations']


def test_l2_does_not_infer_band_support_from_extra_sefd():
    intent = catalogue_demo_intent()
    station = intent.snapshot.config['stations'][0]
    station['bands'] = ['GP4']; station['sefd_jy']['GP4'] = 3000.
    goal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    with pytest.raises(PlannerError, match='SVLBI_CALIBRATION_REQUEST_INVALID'):
        calibration_request(goal, intent.snapshot)


def test_l2_and_l4_reject_unavailable_required_calibration_station():
    from tests.planner.interferometry.test_svlbi_calibration import planned
    schedule = planned()
    schedule.snapshot.config['science'] = deepcopy(plan().snapshot.config['science'])
    station = schedule.snapshot.config['stations'][0]
    station['availability'] = []
    assert '1357_SVLBI_CALIBRATION_VISIBILITY' in {v.code for v in check_schedule(schedule).violations}
    with pytest.raises(PlannerError, match='SVLBI_SEQUENCE_INVALID'):
        VisibilityObservationEngine().generate(execution(schedule))


def test_production_requires_sources_before_image_or_geometry(monkeypatch):
    from planner.plugins.science import svlbi
    schedule = plan(3)
    schedule.snapshot.sandbox = False
    monkeypatch.setattr(svlbi, 'image_grid', lambda *_: pytest.fail('Preflight must precede image arrays'))
    for station in schedule.snapshot.config['stations']:
        station['provenance']['synthetic'] = False
    with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
        VisibilityObservationEngine().generate(execution(schedule))


@pytest.mark.parametrize('missing', [None, 'synthetic', 'coordinates', 'availability', 'sefd', 'bands'])
def test_production_provenance_contract_is_not_a_claim_of_measured_truth(missing):
    snapshot = demo_intent(scan_count=3).snapshot
    snapshot.sandbox = False
    for station in snapshot.config['stations']:
        # Только проверка формы паспорта. Эти строки не являются реальными измерениями.
        station['provenance'] = dict(synthetic=False, coordinates='fixture:position',
                                    availability='fixture:time', sefd='fixture:sensitivity', bands='fixture:receiver')
    if missing:
        snapshot.config['stations'][0]['provenance'].pop(missing)
        with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
            validate_ground_array(snapshot)
    else:
        assert len(validate_ground_array(snapshot)) == 3


def test_relabelled_sandbox_dataset_cannot_receive_production_score():
    data = VisibilityObservationEngine().generate(execution(plan(3)))
    data.snapshot.sandbox = False
    with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
        VisibilityScienceEngine().infer(data)
