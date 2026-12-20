"""Проверка перехода spacecraft/svlbi через общий ScenarioTask и MSB run_task."""

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.spacecraft_transition_api import (
    RESULT_FORMAT,
    check_transition,
    transition_request,
    transition_schema,
)
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask


class CheckSpacecraftTransition(ScenarioTask):
    """Проверить переход к цели по полному префиксу с ресурсами и native SOAP."""

    TASK = "check_spacecraft_transition"
    PARAMETERS_SCHEMA = object_schema({'goal_id': {'type': 'string'}, 'start_epoch': {'type': 'string'},
        'requested_duration_s': {'type': 'number'}, 'prefix_name': {'type': ['string', 'null']},
        'expected_start_state': {'type': ['object', 'null']},
        'required_momentum_margin': transition_schema()['properties']['constraints']['properties']['required_momentum_margin'],
        'timeout_seconds': {'type': 'number'}}, required=('goal_id', 'start_epoch', 'requested_duration_s'),
        error_code='1589_TRANSITION_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (RESULT_FORMAT,)

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        """Check canonical transition input and units before enqueue; do not call the twin."""
        cls._request(context, obj, attributes)
        context.registry.resolve('twin', obj.scenario)

    @staticmethod
    def _request(context, obj, attributes):
        options = attributes.copy()
        name = options.pop('prefix_name', None)
        prefix = context.materialize(context.project.get_item(name)) if name else None
        intent = context.materialize(obj)
        return intent, transition_request(intent, prefix=prefix, **options)

    def run_experimentintent(self, obj, attributes):
        """goal_id, start_epoch и requested_duration_s, prefix_name — объект проекта."""
        if attributes.get('prefix_name') == '':
            raise PlannerError("TRANSITION_PREFIX_INVALID", "prefix_name должен ссылаться на сохранённый план")
        obj, request = self._request(self.planner, obj, attributes)
        response = check_transition(request, twin=self.engine("twin", obj.scenario))
        return self.keep(DataProduct(name="transition-check", format_id=RESULT_FORMAT,
            data=response, data_schema=transition_schema(RESULT_FORMAT), provenance={
                "source_intent": obj.name, "source_intent_fingerprint": obj.fingerprint(),
                "request_hash": response["request_hash"], "request": request,
                "native_artifact_policy": "retained_in_existing_soap_history",
                "validity_scope": response["validity_scope"]}))


TASKS = (CheckSpacecraftTransition,)
