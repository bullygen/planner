"""Явные маршруты наземных станций к получателям данных и их часы транспорта."""

from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.spacecraft_delivery_clock import ROUTED_CLOCK, delivery_clock


def configure_delivery_routes(intent, routes, *, readout_policy=None):
    """Новая версия входа: station_id → receiver_id и latency_parameter паспорта.

    readout_policy='proportional' явно делит каждый элемент непрерывного FIFO
    между независимыми каналами по скоростям. Без правила неоднозначное
    распределение остаётся неизвестным. Неизвестные параметры часов сохраняются.
    """
    if readout_policy not in (None, "proportional"):
        raise PlannerError("STORAGE_READOUT_POLICY_INVALID", "Поддержано явное proportional")
    result = intent.clone()
    storage = result.scenario.config["resources"]["storage"]
    storage["delivery_clock"] = {"model": ROUTED_CLOCK, "routes": deepcopy(routes)}
    if readout_policy is not None:
        storage["readout_policy"] = readout_policy
    delivery_clock(result.scenario)
    return result
