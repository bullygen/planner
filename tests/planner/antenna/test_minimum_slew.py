"""L1 antennaarray: маленькая готовая трасса, без поиска и реального движения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.errors import PlannerError
from planner.operations.workflow import objective_values
from planner.plugins.outer.antenna.minimum_slew import MinimumSlew


def execution():
    actions = [NS(name=key, kind='science_scan', resources=['A', 'B', 'C'], duration_s=25.) for key in ('scan-1', 'scan-2')]
    rows = [dict(action_id=action.name, station_id=station, slew_duration_s=duration, slew_path_deg=path)
            for action, times, paths in zip(actions, [(10., 20., 30.), (40., 10., 5.)], [(1., 2., 3.), (4., 5., 6.)])
            for station, duration, path in zip(action.resources, times, paths)]
    snapshot = NS(domain='antennaarray', config={'objectives': [
        dict(name='time', source='execution', metric='total_network_slew_time_s', direction='min', unit='min'),
        dict(name='path', source='execution', metric='total_slew_path_deg', direction='min', unit='deg')]})
    return NS(schedule=NS(snapshot=snapshot), executed_actions=actions, success=True, telemetry=rows,
              telemetry_units={'slew_duration_s': 's', 'slew_path_deg': 'deg'})


def test_network_max_and_axis_path_are_independent_and_l1_converts_units():
    twin = execution()
    original = deepcopy(twin.telemetry)
    summary = MinimumSlew().summarize(twin)
    assert summary['metrics'] == {'max_network_slew_time_s': 40., 'total_network_slew_time_s': 70., 'total_slew_path_deg': 21.}
    assert [r['network_slew_time_s'] for r in summary['per_scan']] == [30., 40.]
    twin.metrics, twin.metric_units = summary['metrics'], summary['metric_units']
    values = objective_values(twin.schedule, NS(), twin)
    assert values == {'time': 70. / 60., 'path': 21.}
    assert twin.telemetry == original
    twin.telemetry_units['slew_duration_s'] = 'min'
    assert MinimumSlew().summarize(twin)['metrics']['max_network_slew_time_s'] == 2400.


@pytest.mark.parametrize('defect', ['missing_station', 'duplicate', 'unknown_station', 'missing_path', 'negative', 'nan', 'bool'])
def test_incomplete_or_invalid_telemetry_cannot_look_cheaper(defect):
    twin = execution()
    if defect == 'missing_station': twin.telemetry.pop()
    elif defect == 'duplicate': twin.telemetry.append(dict(twin.telemetry[0]))
    elif defect == 'unknown_station': twin.telemetry[0]['station_id'] = 'D'
    elif defect == 'missing_path': twin.telemetry[0].pop('slew_path_deg')
    else: twin.telemetry[0]['slew_path_deg'] = {'negative': -1., 'nan': float('nan'), 'bool': True}[defect]
    code = '0669_METRIC_VALUE_INVALID' if defect in ('bool', 'nan') else '0673_MINIMUM_SLEW_TRACE_INVALID'
    with pytest.raises(PlannerError, match=code):
        MinimumSlew().summarize(twin)


def test_unit_absence_or_energy_alias_is_not_angular_path():
    twin = execution()
    twin.telemetry_units.pop('slew_path_deg')
    with pytest.raises(PlannerError, match='UNIT_MISSING'):
        MinimumSlew().summarize(twin)
    twin.telemetry_units['slew_path_deg'] = 'J'
    with pytest.raises(PlannerError, match='UNIT_INCOMPATIBLE'):
        MinimumSlew().summarize(twin)


def test_other_snapshot_or_failed_plan_cannot_use_antenna_objective():
    twin = execution()
    twin.success = False
    with pytest.raises(PlannerError, match='MINIMUM_SLEW_UNCONFIRMED'):
        MinimumSlew().summarize(twin)
    twin.success = True
    twin.schedule.snapshot.domain = 'spacecraft'
    with pytest.raises(PlannerError, match='ENGINE_DOMAIN_MISMATCH'):
        MinimumSlew().summarize(twin)


def test_empty_plan_has_zero_motion_cost_without_claiming_science():
    twin = execution()
    twin.telemetry, twin.executed_actions = [], []
    assert set(MinimumSlew().summarize(twin)['metrics'].values()) == {0.}


def test_antenna_twin_exports_metrics_from_short_analytic_motion(monkeypatch):
    from tests.fixtures.antenna import checked_plan
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    twin = AntennaTwin().simulate_nominal(checked_plan(monkeypatch))
    assert twin.success
    assert twin.metrics == MinimumSlew().summarize(twin)['metrics']
    assert twin.metric_units == MinimumSlew.METRIC_UNITS
    twin.schedule.snapshot.config['objectives'] = [dict(name='slew', source='execution',
        metric='total_network_slew_time_s', direction='min', unit='s')]
    assert objective_values(twin.schedule, NS(), twin) == {'slew': twin.metrics['total_network_slew_time_s']}
