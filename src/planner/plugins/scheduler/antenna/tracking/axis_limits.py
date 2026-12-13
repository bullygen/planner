"""Necessary kinematic bounds for the antenna resource shared by two exposures."""
from functools import lru_cache
from itertools import combinations

from planner.physics.antenna.antenna import initial_drive_state
from planner.physics.astrometry.geometry import az_el


def install_axis_limits(problem, goals, stations, sources, *, epoch, eop, origin, quantum, max_pair_cells):
    """Use the speed stated for each drive. Full acceleration and tracking remain in L3."""
    def reachable(first, second, speeds, seconds):
        az = abs((first[0] - second[0] + 180.) % 360. - 180.)
        el = abs(first[1] - second[1])
        return az <= speeds[0]*seconds + 1e-8 and el <= speeds[1]*seconds + 1e-8

    for station in stations:
        if 'ecef_m' not in station:
            continue  # A local drive model can supply its own directions.
        scans = {i:g for i,g in enumerate(goals) if g.kind == 'science_scan' and station['station_id'] in g.resources}
        if not scans:
            continue
        speeds = (station['max_az_speed_deg_s'], station['max_el_speed_deg_s'])
        if min(speeds) <= 0.:
            continue  # The physical provider validates the declared drive.
        most = max(180. / speed for speed in speeds)
        state = initial_drive_state(station)
        initial = (state['az_deg'], state['el_deg'])

        @lru_cache(maxsize=16384)
        def direction(target, moment, station=station):
            return az_el(sources[target], station, epoch, moment, eop)

        for i, goal in scans.items():
            def from_initial(p, goal=goal, direction=direction, initial=initial, speeds=speeds, most=most):
                start = origin + p.start*quantum
                return float(start >= most or reachable(initial, direction(goal.target_id, start), speeds, start))
            problem.add_placement_suitability(i, from_initial)
        # GDS compiles custom pair callbacks over their product domains. Large grids
        # still use the full transition provider and each single-placement bound.
        pair_count = len(scans) * (len(scans) - 1) // 2
        if pair_count * problem.horizon**2 > max_pair_cells:
            continue
        for (i, first), (j, second) in combinations(scans.items(), 2):
            def between(left, right, first=first, second=second, direction=direction, speeds=speeds, most=most):
                before, after = first, second
                if right.start < left.start:
                    left, right, before, after = right, left, second, first
                end = origin + left.start*quantum + before.duration_s
                start = origin + right.start*quantum
                gap = start - end
                if gap < 0. or gap >= most:
                    return float(gap >= 0.)
                return float(reachable(direction(before.target_id,end), direction(after.target_id,start), speeds,gap))
            problem.add_pair_suitability(i, j, between)
