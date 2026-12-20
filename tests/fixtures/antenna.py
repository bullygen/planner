"""Historical synthetic inputs used only for numerical regression."""

import math
from types import SimpleNamespace as NS

import erfa
import numpy as np
import pytest

from planner.domain import (
    Action,
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ModelSnapshot,
    ScheduleCandidate,
    SyntheticDataset,
    TimeWindow,
)

from planner.physics.astrometry.geometry import times


class Providers:
    """Capture the two GDS callbacks without starting the solver."""

    def set_duration_provider(self, callback, *args):
        self.operation = callback

    def set_transition_provider(self, callback, *args):
        self.transition = callback


def scan_pair(experiment):
    """Two exposures of the same source, five seconds apart."""
    from planner.domain import PlanNode
    goal = experiment.goals.get('scan-0')
    return PlanNode(name='Пара сканов', level='block',
        bounds=[TimeWindow(name='session', start_s=50., end_s=180.)],
        actions=[Action(name=name, goal_id=name, start_s=start, duration_s=20.,
                        target_id=goal.target_id, kind=goal.kind, resources=goal.resources)
                 for name, start in [('first', 0.), ('second', 25.)]])


def demo_intent(*, seed=42, scan_count=8):
    """Создать компактное расписание с геометрией и механикой, без генерации данных."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    snapshot = ModelSnapshot(frame="ICRF", name="antenna-demo", domain="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", snapshot=snapshot, goals=goals, seed=seed)


def checked_plan(monkeypatch, *, cumulative_slew_deg=0., long_slew_threshold_deg=None, long_slew_count=0):
    from planner.physics.antenna import antenna
    from planner.plugins.scheduler.checker import check_schedule

    import planner.plugins.twin.antenna.antennaarray as twin
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (4. + .1*t, 1. + .01*t))
    monkeypatch.setattr(twin, 'visibility', lambda *args, **kwargs: {'visible': True, 'elevation_margin_deg': 1.})
    stations = [{'station_id': key, 'initial_state': {'az_deg': 0., 'el_deg': 1., 'cumulative_slew_deg': cumulative_slew_deg},
                 'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 89.], 'min_elevation_deg': -5.,
                 'max_az_speed_deg_s': 3., 'max_el_speed_deg_s': 3.,
                 'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 2.}
                for key in ('A', 'B', 'C', 'idle')]
    if long_slew_threshold_deg is not None:
        for station in stations:
            station['long_slew_threshold_deg'] = long_slew_threshold_deg
            station['initial_state']['long_slew_count'] = long_slew_count
    config = {'stations': stations, 'sources': [{'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}], 'minimum_stations_per_science_scan': 3,
              'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}, 'scan_duration_range_s': [1., 30.]}
    snapshot = ModelSnapshot(frame="ICRF", name='analytic', domain='antennaarray', epoch_utc='2026-10-09T00:00:00Z',
        horizon_s=20., time_quantum_s=1., config=config, profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='test'))
    goal = ObservationGoal(name='scan', kind='science_scan', target_id='fixed', duration_s=2., resources=['A', 'B', 'C'])
    goals = Goals(name='goals')
    goals.add(goal)
    action = Action(name='scan', goal_id='scan', kind='science_scan', target_id='fixed', resources=goal.resources,
                    start_s=10., duration_s=2.)
    checked = check_schedule(ScheduleCandidate(name='plan', snapshot=snapshot, goals=goals, actions=[action]), dynamics=True)
    assert checked.status == 'FEASIBLE'
    return checked


def outage(at=11, end=13, **extra):
    return {'type': 'station_outage', 'station_ids': ['A'],
            'at_utc': f'2026-10-09T00:00:{at:02d}Z', 'end_utc': f'2026-10-09T00:00:{end:02d}Z', **extra}


def correlated_data():
    snapshot = demo_intent(scan_count=2).snapshot
    snapshot.profile.observation, snapshot.profile.science = "eop", "fisher"
    snapshot.config["science"] = {}
    snapshot.config["objectives"] = [{"name":"sigma_ut1", "source":"science", "metric":"sigma_ut1_s", "direction":"min", "unit":"s"}]
    snapshot.config["science"]["prior_covariance_scaled"] = (np.eye(3)*100).tolist()
    snapshot.config["science"]["eop_sigma_thresholds"] = {"sigma_xp_rad": .85, "sigma_yp_rad": .85, "sigma_ut1_s": .85}
    covariance = np.eye(6) * .8 + .2
    design = np.vstack((np.eye(3), np.eye(3)))
    return SyntheticDataset(name="linear-fixture", snapshot=snapshot, schedule_hash="fixture",
        records=[{"scan_end_s": 10. if i < 3 else 20.} for i in range(6)],
        arrays={"design": design.tolist(), "covariance": covariance.tolist(), "parameter_scales": [1., 1., 1.]})


def error_row(weight, error, *, identifiable=True):
    """Заданные ошибки в физических единицах, не результат симуляции сети."""
    scales = np.array([1e-9, 1e-9, 1e-5])
    return {'weight': weight, 'science': {'metrics': {'identifiable': identifiable},
        'inference': {'parameter_names': ['xp_rad', 'yp_rad', 'ut1_s'],
                      'truth': [0., 0., 0.], 'estimate': (np.asarray(error)*scales).tolist(),
                      'covariance': np.diag(scales**2).tolist()}}}


def linear_data(*, thresholds=False):
    data=correlated_data()
    if not thresholds:data.snapshot.config['science'].pop('eop_sigma_thresholds')
    data.arrays.update(residual=[0.]*6,truth_scaled=[0.]*3,parameter_names=['xp_rad','yp_rad','ut1_s'])
    return data


def progress_fixture():
    from planner.plugins.science.antenna.antenna_progress import observation_progress

    snapshot=correlated_data().snapshot
    actions=[Action(name=str(i),goal_id=str(i),target_id='source-'+str(i),kind='science_scan',
        resources=['A','B','C'],start_s=10.*i,duration_s=5.) for i in range(3)]
    execution=NS(schedule=NS(snapshot=snapshot,actions=actions),executed_actions=actions[:2])
    return observation_progress(execution,[{'scan_id':'0'}]*3)


def error_summary():
    from planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors

    return summarize_eop_errors([error_row(.2,[1.,2.,3.]),error_row(.6,[3.,2.,1.]),
                                error_row(.2,[100.,100.,100.],identifiable=False)],.95)


def quality_fixture(monkeypatch, *, nside=1):
    """Две равновеликие ячейки, три скана, одна не участвующая станция."""
    from astropy import units as u
    from astropy_healpix import HEALPix

    hp = HEALPix(nside=1, order='nested')
    lon, lat = hp.healpix_to_lonlat(np.array([0, 4]))
    sources = [dict(source_id=str(i), ra_rad=float(lon[i].to_value(u.rad)), dec_rad=float(lat[i].to_value(u.rad)),
                    frame='ICRF', quality={'custom_weight': float(2 + 2*i)}) for i in range(2)]
    stations = [dict(station_id=key) for key in ['A', 'B', 'C', 'unused']]
    snapshot = NS(domain='antennaarray', horizon_s=120., epoch_utc='2026-10-10T00:00:00Z', config={
        'sources': sources, 'stations': stations, 'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.},
        'science': {'sky_coverage': {'nside': nside, 'window_s': 30.}}})
    actions = [Action(name=f'scan-{i}', goal_id=f'g-{i}', kind='science_scan', target_id=str(i // 2),
                      start_s=40.*i, duration_s=20., resources=['A', 'B', 'C']) for i in range(3)]
    execution = NS(schedule=NS(snapshot=snapshot), executed_actions=actions)
    records = [{'scan_id': action.name} for action in actions for _ in range(3)]
    calls = []
    def geometry(source, station, epoch, t, eop):
        calls.append((station['station_id'], t))
        return math.degrees(source['ra_rad']), math.degrees(source['dec_rad'])
    monkeypatch.setattr('planner.plugins.science.antenna.antenna_quality.az_el', geometry)
    return execution, records, calls


@pytest.fixture(scope="module")
def evaluated():
    """Единый настоящий короткий прогон GDS, twin, synthetic delays, inference."""
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from planner.plugins.science.astrometry.antennaarray import EopObservationEngine, FisherScienceEngine
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    from tests.fixtures.ariadna_cases import scientific_intent
    intent = scientific_intent(scan_count=8)
    plan = GdsScheduler().plan(intent)
    assert plan.status == "FEASIBLE", [v.to_dict() for v in plan.violations]
    twin = AntennaTwin().simulate_nominal(plan)
    data = EopObservationEngine().generate(twin, seed=42)
    return intent, plan, twin, data, FisherScienceEngine().infer(data)
