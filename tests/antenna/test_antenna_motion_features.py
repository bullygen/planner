"""Только кодирование одного графа, без обучения, генерации датасетов и PyTorch."""

from types import SimpleNamespace

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    NODE_FEATURES,
    build_graph,
    require_graph_schema,
)


def graph_fixture():
    goal = SimpleNamespace(name='goal', kind='science_scan', target_id='fixed', duration_s=1., priority=1.,
                           windows=[], parameters={}, resources=['A'], optional=False)
    scenario = SimpleNamespace(scenario='antennaarray', horizon_s=10., config={
        'sources': [{'source_id': 'fixed', 'ra_rad': 0., 'dec_rad': 0.}],
        'stations': [{'station_id': 'A', 'initial_state': {'az_deg': 10., 'el_deg': 20.,
                                                        'az_velocity_deg_s': 2., 'el_velocity_deg_s': -.5}}]})
    return build_graph(SimpleNamespace(scenario=scenario, goals=SimpleNamespace(get_items=lambda: [goal])))


def test_graph_retains_axis_velocities_with_versioned_feature_schema():
    graph = graph_fixture()
    require_graph_schema(graph)
    assert graph['schema'] == FEATURE_SCHEMA == 'planning-graph-1.2'
    station = graph['node_types'].index('antennaarray:resource')
    row = dict(zip(NODE_FEATURES, graph['node_features'][station], strict=True))
    assert row['resource_initial_az_velocity_deg_s'] == 2.
    assert row['resource_initial_el_velocity_deg_s'] == -.5
    assert all(len(row) == len(NODE_FEATURES) for row in graph['node_features'])


@pytest.mark.parametrize('old_schema', [True, False])
def test_incompatible_graph_is_rejected_before_normalization_or_network(old_schema):
    graph = graph_fixture()
    if old_schema:
        graph['schema'] = 'planning-graph-1.0'
    else:
        graph['node_features'][0] = graph['node_features'][0][:-2]
    with pytest.raises(PlannerError, match='TRAINING_SCHEMA_UNSUPPORTED'):
        require_graph_schema(graph)
