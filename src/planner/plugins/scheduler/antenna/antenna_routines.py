"""L2 antennaarray: библиотечная процедура сетевого скана без ресурсов КА."""

from planner.errors import PlannerError
from planner.plugins.scheduler.constraints.routine_common import build_goal
from planner.plugins.scheduler.constraints.routine_common import require_condition_capability


class AntennaScanRoutine:
    """Именованная процедура использует существующие приводы L3 и измерения ПВЗ L4."""

    ID, VERSION, SCENARIOS = "antenna_scan", "1.1", ("antennaarray",)
    IMPLEMENTATION_FILES = {"common": '../constraints/routine_common.py', "registry": '../../../runtime/engines/routines.py',
                            "contract": '../../../domain/simulation/routines.py', "conditions": '../../../domain/simulation/routine_conditions.py'}
    IMPLEMENTATION_PACKAGES = ("jsonschema",)

    def compile(self, definition, parameters, scenario, *, engines, **arguments):
        """Поддерживаемые модели выбираются явно, а не выводятся из названия процедуры."""
        if (definition.kind != "science_scan" or definition.simulator_action != "antenna_track"
                or definition.science_hook != "eop" or engines.resolve("twin", scenario).spec.plugin_id != "antenna"
                or engines.resolve("observation", scenario).spec.plugin_id != "eop"):
            raise PlannerError("ROUTINE_ADAPTER_MISMATCH", "antenna_scan требует antenna_track, twin antenna и science_hook eop")
        goal = build_goal(definition, parameters, scenario, **arguments, state_sources=("antenna_station",),
            state_validators={"antenna_station": validate_station_selector}, model_refs={
            "nominal_duration_model": "explicit_duration_s", "resource_effect_model": "station_occupancy",
            "state_effect_model": "antenna_drive_v3"})
        stations = {s["station_id"] for s in scenario.config["stations"]}
        if not set(goal.resources) <= stations:
            raise PlannerError("ROUTINE_RESOURCE_INVALID", "Ресурс антенного скана должен быть станцией данного сценария")
        require_condition_capability(goal, engines.resolve("twin", scenario))
        return goal


def validate_station_selector(selector, resources):
    """Участник антенной процедуры; другие модели определяют свои селекторы."""
    if set(selector) != {"station_id"} or (selector["station_id"] != "*" and selector["station_id"] not in resources):
        raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "Укажите state_selector.station_id участника или * для всех участников")
