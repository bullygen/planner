"""Правила выбора модели, чтения запроса и порядка целей для L1 и L2."""

from planner.domain import ExperimentIntent, ModelRegistryEntry
from planner.errors import PlannerError
from planner.ports.schema import packaged_validator, validate_record


def validator(kind):
    return packaged_validator('planner.ports', kind)


def validate_message(value, kind):
    """Закреплённая схема без remote refs; конечный JSON без ещё одной полной копии."""
    validate_record(value, validator(kind),
        code='0502_INFERENCE_REQUEST_INVALID', invalid_json='Сообщение должно быть конечным JSON',
        invalid_schema='Сообщение не соответствует публичной схеме')
    return value


def request_intent(source, order, expected, *, mask=False):
    """JSON может менять порядок ключей. Маска L2 включает также добавленные действия."""
    intent = ExperimentIntent.from_dict(source)
    goals = intent.goals.get_all()
    if list(goals) != order:
        names = set(order)
        if not goals.keys() <= names or (not mask and len(names) != len(goals)):
            raise PlannerError('INFERENCE_REQUEST_INVALID', 'Порядок целей не соответствует запросу')
        intent.goals.set_items({key: goals[key] for key in order if key in goals})
    if expected is not None and intent.to_dict() != expected.to_dict():
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'Задача в запросе не соответствует объекту MSB propose')
    return intent


def model_entry(planner, model_id):
    """Выбрать конечную запись одной явной цепочки допуска тех же весов.

    Порядок вставки и время не определяют выбор. Ветви, циклы, разные
    контракты или независимые записи с одним ID требуют явного разрешения.
    Исключённая последняя версия не заменяется прежней PRODUCTION.
    """
    by_name = {value.name: value for value in planner.project.get_all().values()
               if isinstance(value, ModelRegistryEntry) and value.contract.get('model_id') == model_id}
    def ambiguous():
        raise PlannerError('MODEL_ENTRY_REQUIRED', 'model_id должен задавать одну непротиворечивую цепочку записей', model_id=model_id)
    parents = set()
    for value in by_name.values():
        parent = value.provenance.get('parent_entry')
        if parent is not None:
            if not isinstance(parent, str) or not parent:
                ambiguous()
            parents.add(parent)
    leaves = by_name.keys() - parents
    if len(leaves) != 1:
        ambiguous()
    selected, seen = by_name[leaves.pop()], set()
    current = selected
    while current is not None:
        if current.name in seen or current.contract != selected.contract:
            ambiguous()
        seen.add(current.name)
        current = by_name.get(current.provenance.get('parent_entry'))
    if len(seen) != len(by_name):
        ambiguous()
    return selected
