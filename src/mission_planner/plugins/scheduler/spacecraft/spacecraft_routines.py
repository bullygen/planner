"""L2 spacecraft/svlbi: процедуры существующего SOAP и модели ресурсов КА."""

from mission_planner.domain import Action
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.routine_common import build_goal
from mission_planner.plugins.scheduler.routine_common import require_condition_capability


class SoapActionRoutine:
    """Параметры эффекта идут в штатный L3; значения состояния вручную не присваиваются."""

    ID, VERSION, SCENARIOS = "soap_action", "1.1", ("spacecraft", "svlbi")
    IMPLEMENTATION_FILES = {"common": '../routine_common.py', "registry": '../../../app/routines.py',
                            "contract": '../../../domain/routines.py',
                            "conditions": '../../../domain/routine_conditions.py',
                            "instrument": '../../twin/spacecraft/spacecraft_instrument.py',
                            "sky_field": '../../../physics/spacecraft/sky_field.py', "native_actions": '../../twin/spacecraft/soap_twin.py'}
    IMPLEMENTATION_PACKAGES = ("jsonschema",)

    def recompile_bound(self, definition, goal, scenario, *, engines):
        """Составная миссия сохраняет команды SOAP, условия и дочерний L4 hook."""
        from mission_planner.plugins.scheduler.routine_common import recompile_bound_goal
        return recompile_bound_goal(self, definition, goal, scenario, engines=engines)

    def compile(self, definition, parameters, scenario, *, engines, **arguments):
        """Новая процедура использует явное отображение на доступную native команду."""
        if engines.resolve("twin", scenario).spec.plugin_id != "soap" or definition.simulator_action not in {"stop", "scan", "slew", "dump"}:
            raise PlannerError("ROUTINE_ADAPTER_MISMATCH", "soap_action требует twin soap и поддерживаемую native команду")
        if definition.science_hook is not None and definition.science_hook != engines.resolve("observation", scenario).spec.plugin_id:
            raise PlannerError("ROUTINE_SCIENCE_MISMATCH", "science_hook должен соответствовать выбранному observation engine")
        goal = build_goal(definition, parameters, scenario, **arguments,
            state_sources=("soap_telemetry", "soap_ephemeris", "spacecraft_resources"), model_refs={
            "nominal_duration_model": "explicit_duration_s", "resource_effect_model": "spacecraft_resources",
            "state_effect_model": "soap_attitude"})
        mapping = dict(goal.parameters.get("soap", {}))
        if "kind" in mapping and mapping["kind"] != definition.simulator_action:
            raise PlannerError("ROUTINE_ADAPTER_MISMATCH", "Параметры не могут подменить команду определения")
        mapping["kind"] = definition.simulator_action
        science = definition.science_hook is not None
        if "produces_observations" in goal.parameters and goal.parameters["produces_observations"] != science:
            raise PlannerError("ROUTINE_SCIENCE_MISMATCH", "Параметры не могут подменить science_hook определения")
        goal.parameters = {**goal.parameters, "soap": mapping, "produces_observations": science}
        if "spacecraft" not in goal.resources:
            raise PlannerError("ROUTINE_RESOURCE_INVALID", "Процедура SOAP должна занимать spacecraft")
        from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import InstrumentAdapter
        action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind,
            target_id=goal.target_id, start_s=0., duration_s=goal.duration_s,
            resources=goal.resources, parameters=goal.parameters)
        InstrumentAdapter.validate(action)
        from types import SimpleNamespace
        from mission_planner.plugins.twin.spacecraft.soap_twin import action_sequence
        try:
            action_sequence(SimpleNamespace(actions=[action]))
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Неполные параметры native команды SOAP") from error
        require_condition_capability(goal, engines.resolve("twin", scenario))
        return goal
