"""Проверка перехода spacecraft/svlbi через общий ScenarioTask и MSB run_task."""

from copy import deepcopy

from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.spacecraft_transition_api import (
    RESULT_FORMAT,
    check_transition,
    transition_request,
    transition_schema,
)
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


class CheckSpacecraftTransition(ScenarioTask):
    """Проверить переход к цели по полному префиксу с ресурсами и native SOAP."""

    TASK = "check_spacecraft_transition"
    PARAMETERS_SCHEMA = object_schema({'goal_id': {'type': 'string'}, 'start_epoch': {'type': 'string'},
        'requested_duration_s': {'type': 'number'}, 'prefix_name': {'type': ['string', 'null']},
        'expected_start_state': {'type': ['object', 'null']},
        'required_momentum_margin': transition_schema()['properties']['constraints']['properties']['required_momentum_margin'],
        'timeout_seconds': {'type': 'number'}}, required=('goal_id', 'start_epoch', 'requested_duration_s'),
        error_code='TRANSITION_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (RESULT_FORMAT,)

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        """Check canonical transition input and units before enqueue; do not call the twin."""
        options = deepcopy(attributes)
        name = options.pop('prefix_name', None)
        prefix = context.materialize(context.project.get_item(name)) if name else None
        transition_request(context.materialize(obj), prefix=prefix, **options)
        context.registry.resolve('twin', obj.scenario)

    def run_experimentintent(self, obj, attributes):
        """goal_id, start_epoch и requested_duration_s; prefix_name — объект проекта."""
        required = {"goal_id", "start_epoch", "requested_duration_s"}
        allowed = required | {"prefix_name", "expected_start_state", "required_momentum_margin", "timeout_seconds"}
        if not required <= set(attributes) or set(attributes) - allowed:
            raise PlannerError("TRANSITION_REQUEST_INVALID", "Укажите цель, старт UTC и выделенную длительность")
        options = deepcopy(attributes)
        prefix_name = options.pop("prefix_name", None)
        if prefix_name is not None and (not isinstance(prefix_name, str) or not prefix_name):
            raise PlannerError("TRANSITION_PREFIX_INVALID", "prefix_name должен ссылаться на сохранённый план")
        prefix = self.planner.materialize(self.planner.project.get_item(prefix_name)) if prefix_name else None
        obj = self.planner.materialize(obj)
        request = transition_request(obj, prefix=prefix, **options)
        response = check_transition(request, twin=self.engine("twin", obj.scenario))
        return self.keep(DataProduct(name="transition-check", format_id=RESULT_FORMAT,
            data=response, data_schema=transition_schema(RESULT_FORMAT), provenance={
                "source_intent": obj.name, "source_intent_fingerprint": obj.fingerprint(),
                "request_hash": response["request_hash"], "request": request,
                "native_artifact_policy": "retained_in_existing_soap_history",
                "validity_scope": response["validity_scope"]}))


TASKS = (CheckSpacecraftTransition,)
