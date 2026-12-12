"""Existing results expose native decisions without historical preview overlays."""
from types import SimpleNamespace

from aps_app.projects.calendar.solver import inspector


def test_network_view_ignores_saved_weight_previews():
    view = {'schema': 'gds-search-view-1', 'methods': ['solve_gds'], 'goals': [],
            'network': {'nodes': [{'bias': 1.}], 'edges': []}, 'weight_callback': {'frames': [{}]}}
    plan = SimpleNamespace(diagnostics={'gds_search_view': view}, provenance={}, goals=None)
    evidence = inspector(plan, section='network')['search']
    assert evidence['methods'] == ['solve_gds']
    assert 'network' not in evidence and 'weight_callback' not in evidence
