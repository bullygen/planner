"""Малый связанный контроль: реальный антенный L3 и аналитический бортовой поток."""

from antenna.receiver_cases import receiver_plan
from spacecraft.test_delivery_clock import plan_with_clock

from mission_planner.domain import Goals, ObservationGoal, TimeWindow
from mission_planner.domain.plans import schedule_hash
from mission_planner.physics.astrometry.geometry import earth_matrix, eop_values
from mission_planner.physics.astrometry.moving_target import TrajectoryDirection
from mission_planner.physics.spacecraft.trajectory import SampledTrajectory
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.plugins.experiment.data_transport.reception import receiver_admission


def reception_case(*, step=2.0, capacity=160.0, end=3.5, channels=("a",), receiver_id="a"):
    sender = plan_with_clock(step)
    ground, original = receiver_plan()
    station = ground.scenario.config["stations"][0]
    sender.actions[-1].parameters.update(
        channel_ids=list(channels),
        channel_rates_bps=[160.0] * len(channels),
        ground_links=[
            {"channel_id": channel, "station_id": receiver_id, "station_ecef_m": station["ecef_m"]}
            for channel in channels
        ],
    )
    import numpy as np

    rotation = earth_matrix(ground.scenario.epoch_utc, 0.0, *eop_values(ground.scenario.config)).T
    raw = original.to_dict()
    raw["positions_m"] = [
        (rotation @ np.array([7378137.0, 500000.0 + 10.0 * t, 120000.0])).tolist() for t in (0.0, 30.0)
    ]
    raw["velocities_m_s"] = [(rotation @ np.array([0.0, 10.0, 0.0])).tolist()] * 2
    orbit = SampledTrajectory(**(raw | {"provenance": {"schedule_hash": schedule_hash(sender)}}))
    ground.scenario.horizon_s = 6.0
    ground.scenario.time_quantum_s = 0.5
    action = ground.actions[1]
    action.start_s, action.duration_s = 3.0, end - 3.0
    ground.actions = [action]
    ground.goals = Goals(name="receive-only")
    ground.goals.add(
        ObservationGoal(
            name=action.goal_id,
            kind=action.kind,
            target_id=action.target_id,
            resources=action.resources,
            duration_s=action.duration_s,
            windows=[TimeWindow(name="contact", start_s=3.0, end_s=end)],
        )
    )
    direction = TrajectoryDirection(
        orbit, station, ground.scenario.epoch_utc, eop_values(ground.scenario.config)
    )
    station["initial_state"] = dict(zip(("az_deg", "el_deg"), direction(0.0), strict=True))
    checked = check_schedule(ground)
    result = AntennaTwin().with_inputs({"spacecraft": orbit}).simulate_nominal(checked)
    assert result.success, [v.to_dict() for v in result.feedback.violations]
    admission = receiver_admission(
        "permission",
        result,
        orbit,
        target_id="spacecraft",
        station_id=receiver_id,
        capacity_bps=capacity,
        capacity_source="synthetic fixture; no RF calculation",
    )
    return sender, admission, result, orbit
