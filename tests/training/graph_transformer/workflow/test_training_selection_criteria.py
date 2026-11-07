"""Training §30: точная геометрия двух прямоугольников и размерные пороги."""

from copy import deepcopy

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.workflow.active_criteria import (
    HypervolumeImprovement,
    boundary_result,
    validate_criteria,
)

SOURCES = {
    'objective:time': {'tier': 'fast', 'unit': 's', 'definition': {'direction': 'min'}},
    'objective:yield': {'tier': 'expensive', 'unit': '1', 'definition': {'direction': 'max'}},
    'resource:temperature': {'tier': 'expensive', 'unit': 'K'},
}


def configuration():
    return {'selection_priority': ['pareto_improvement', 'physical_boundary', 'prediction_error'],
        'evidence': {'datasets': ['measured'], 'max_episodes': 3, 'max_instances': 2},
        'physical_boundary': {'resource:temperature': {'bound': 12., 'side': 'lower', 'distance': 1., 'unit': 'K'}},
        'prediction_error': {'scope': 'instance', 'thresholds': {'resource:temperature': {'absolute': 2., 'unit': 'K'}}},
        'pareto_improvement': {'objectives': ['objective:time', 'objective:yield'],
            'scales': {'objective:time': 60., 'objective:yield': 1.},
            'reference_point': {'objective:time': 240., 'objective:yield': 0.},
            'units': {'objective:time': 's', 'objective:yield': '1'}, 'minimum_improvement': 0., 'max_archive_points': 2}}


def test_hvi_mixed_directions_units_dominated_duplicates_and_strict_threshold():
    config = configuration()
    validate_criteria(config, SOURCES)
    # Baseline rectangle: time 2 min, yield 2 => area 4. Candidate 1 min, yield 3 => 9.
    points = [{'objective:time': 120., 'objective:yield': 2.}]*2
    predictions = [{'metrics': {'objective:time': 60., 'objective:yield': 3.}},
                   {'metrics': {'objective:time': 180., 'objective:yield': 1.}}]
    rule = config['pareto_improvement']
    rule['minimum_improvement'] = 2.5
    report = HypervolumeImprovement(points, rule, SOURCES).evaluate(predictions)
    assert report['baseline_hypervolume'] == 4.
    assert report['per_model_hvi'] == [5., 0.] and report['mean_hvi'] == 2.5
    assert not report['selected']
    # Same geometry in minutes: changing explicit units and scales preserves dimensionless HV.
    rule['units']['objective:time'], rule['scales']['objective:time'], rule['reference_point']['objective:time'] = 'min', 1., 4.
    assert HypervolumeImprovement(points, rule, SOURCES).evaluate(predictions) == report
    rule['minimum_improvement'] = 2.
    assert HypervolumeImprovement(points, rule, SOURCES).evaluate(predictions)['selected']


@pytest.mark.parametrize('points,predictions', [([], [{'metrics': {}}]),
    ([{'objective:time': 120., 'objective:yield': 2.}], [None])])
def test_no_archive_or_ood_is_unavailable(points, predictions):
    result = HypervolumeImprovement(points, configuration()['pareto_improvement'], SOURCES).evaluate(predictions)
    assert not result['available'] and not result['selected']
    assert result['mean_hvi'] is result['per_model_hvi'] is None


def test_physical_margin_both_sides_equality_ood_and_units():
    rule = configuration()['physical_boundary']
    predictions = [{'metrics': {'resource:temperature': value}} for value in (11., 13., 15.)] + [None]
    report = boundary_result(predictions, rule, SOURCES)
    assert report['selected'] and report['available']
    assert report['heads']['resource:temperature']['predicted_signed_margins'] == [-1., 1., 3., None]
    rule['resource:temperature'].update(side='upper', bound=12000., distance=1000., unit='mK')
    assert boundary_result(predictions, rule, SOURCES)['heads']['resource:temperature']['predicted_signed_margins'] == [1000., -1000., -3000., None]
    assert not boundary_result([None], rule, SOURCES)['available']


@pytest.mark.parametrize('path,value', [
    (('physical_boundary', 'resource:temperature', 'distance'), -1.),
    (('physical_boundary', 'resource:temperature', 'unit'), 's'),
    (('physical_boundary', 'resource:temperature', 'side'), 'min'),
    (('physical_boundary', 'resource:temperature', 'bound'), True),
    (('pareto_improvement', 'scales', 'objective:time'), 0.),
    (('pareto_improvement', 'reference_point', 'objective:time'), 10**1000),
    (('pareto_improvement', 'units', 'objective:time'), 'kg'),
    (('pareto_improvement', 'max_archive_points'), True),
    (('pareto_improvement', 'minimum_improvement'), float('nan')),
    (('prediction_error', 'scope'), 'nearest'),
    (('prediction_error', 'thresholds', 'resource:temperature', 'absolute'), -1.),
    (('evidence', 'datasets'), ['same', 'same']),
    (('evidence', 'max_episodes'), 0), (('evidence', 'max_instances'), 1.5),
])
def test_invalid_scientific_selection_has_no_implicit_defaults(path, value):
    config = configuration()
    target = config
    for key in path[:-1]: target = target[key]
    target[path[-1]] = value
    with pytest.raises(PlannerError, match='AGGREGATION_CONFIG_INVALID'):
        validate_criteria(config, SOURCES)


def test_physical_criteria_cannot_use_fast_proxy():
    sources = deepcopy(SOURCES)
    sources['resource:temperature']['tier'] = 'fast'
    with pytest.raises(PlannerError, match='AGGREGATION_CONFIG_INVALID'):
        validate_criteria(configuration(), sources)


def test_nonfinite_prediction_and_normalization_rejected():
    with pytest.raises(PlannerError, match='MODEL_PREDICTION_INVALID'):
        boundary_result([{'metrics': {'resource:temperature': float('inf')}}], configuration()['physical_boundary'], SOURCES)
    rule = configuration()['pareto_improvement']
    rule['scales']['objective:time'] = 1e-300
    with pytest.raises(PlannerError, match='MODEL_PREDICTION_INVALID'):
        HypervolumeImprovement([{'objective:time': 1e300, 'objective:yield': 2.}], rule, SOURCES)
