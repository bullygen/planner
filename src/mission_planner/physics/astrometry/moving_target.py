"""Геометрическое направление на движущийся аппарат по переданной траектории."""

import json
import math
from hashlib import sha256

import erfa
import numpy as np

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import earth_matrix


class TrajectoryDirection:
    """Az/el WGS84 по одновременным положениям; без рефракции и светового времени.

    Траектория уже должна быть вычислена своим симулятором. Этот объект только
    переводит геоцентрическое положение в направление от наземной станции.
    """

    def __init__(self, trajectory, station, epoch_utc, eop):
        self.trajectory, self.epoch_utc, self.eop = trajectory, epoch_utc, tuple(eop)
        try:
            self.station = np.asarray(station["ecef_m"], dtype=float)
            if (
                self.station.shape != (3,)
                or not np.isfinite(self.station).all()
                or np.linalg.norm(self.station) < 1
            ):
                raise ValueError("station")
            longitude, latitude, _ = erfa.gc2gd(1, self.station)
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError(
                "STATION_COORDINATES_INVALID", "Нужны конечные ненулевые координаты ECEF станции"
            ) from error
        self.east = np.array([-math.sin(longitude), math.cos(longitude), 0.0])
        self.north = np.array(
            [
                -math.sin(latitude) * math.cos(longitude),
                -math.sin(latitude) * math.sin(longitude),
                math.cos(latitude),
            ]
        )
        self.up = np.array(
            [
                math.cos(latitude) * math.cos(longitude),
                math.cos(latitude) * math.sin(longitude),
                math.sin(latitude),
            ]
        )
        shift = float(trajectory.offsets(epoch_utc, 0.0))
        self.interval_s = tuple(value - shift for value in trajectory.interval_s)
        self.identity = sha256(
            json.dumps(
                {
                    "trajectory": trajectory.identity,
                    "station": self.station.tolist(),
                    "epoch": epoch_utc,
                    "eop": list(eop),
                },
                sort_keys=True,
                allow_nan=False,
            ).encode()
        ).hexdigest()

    def __call__(self, time_s):
        position, _ = self.trajectory.sample(self.trajectory.offsets(self.epoch_utc, time_s))
        relative = earth_matrix(self.epoch_utc, time_s, *self.eop) @ position - self.station
        distance = np.linalg.norm(relative)
        if not np.isfinite(distance) or distance <= 0:
            raise PlannerError(
                "TARGET_DIRECTION_UNDEFINED", "Аппарат и станция не задают конечного ненулевого направления"
            )
        relative /= distance
        azimuth = math.degrees(math.atan2(relative @ self.east, relative @ self.north)) % 360.0
        elevation = math.degrees(math.asin(np.clip(relative @ self.up, -1.0, 1.0)))
        return azimuth, elevation
