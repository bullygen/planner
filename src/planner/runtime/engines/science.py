"""Стандартный вызов внешних генераторов и обработчиков научных данных."""
import inspect
from copy import deepcopy

from jsonschema import Draft202012Validator, SchemaError, ValidationError

from planner.domain import SyntheticDataset, TwinRunResult
from planner.domain.simulation.science import (
    checked_inference,
    checked_observations,
    finite_science_payload,
    science_identity,
)
from planner.errors import PlannerError
from planner.ports.schema import check_schema
from planner.ports.runtime_budget import check_budget


def science_contract(engine):
    """Проверить методы и необязательную декларацию формата до вычислений.

    data_schema описывает сериализованный SyntheticDataset. Для существующих
    форматов без этой декларации остаётся предметная проверка самого движка.
    """
    kind = engine.spec.kind
    if kind not in {'observation', 'science'}:
        raise PlannerError('SCIENCE_CONTRACT_INVALID', 'Нужен движок observation или science')
    method = 'generate' if kind == 'observation' else 'infer'
    function = getattr(engine, method, None)
    if not callable(function):
        raise PlannerError('SCIENCE_CONTRACT_INVALID', 'Отсутствует метод L4', method=method)
    try:
        inspect.signature(function).bind(None, **({'seed': 0} if kind == 'observation' else {}))
    except (TypeError, ValueError) as error:
        raise PlannerError('SCIENCE_CONTRACT_INVALID', 'Метод не принимает общий интерфейс L4', method=method) from error
    schema = engine.spec.capabilities.get('data_schema')
    if schema is not None:
        if not isinstance(schema, dict) or schema.get('type') != 'object':
            raise PlannerError('SCIENCE_CONTRACT_INVALID', 'data_schema должна описывать JSON object')
        try:
            check_schema(schema)
        except SchemaError as error:
            raise PlannerError('SCIENCE_CONTRACT_INVALID', 'Неверная схема научных данных') from error
    return schema


def _validate_schema(schema, dataset):
    if schema is None:
        return
    try:
        Draft202012Validator(schema).validate(dataset.to_dict())
    except ValidationError as error:
        raise PlannerError('SCIENCE_DATA_INVALID', 'Данные не соответствуют формату выбранного L4',
                           path=list(error.absolute_path), reason=error.message) from error


def run_science(engine, method, source, *args, caller=None, **options):
    """Выполнить generate/infer на копии и проверить ответ до записи результата.

    caller нужен сохраняемому учебному исполнению для собственных измерений
    вызова; он получает ту же защищённую копию. Проверка формата не удостоверяет
    физическую модель сторонней библиотеки или смысл каждого поля измерений.
    """
    schema = science_contract(engine)
    expected = 'generate' if engine.spec.kind == 'observation' else 'infer'
    if method != expected:
        raise PlannerError('SCIENCE_CONTRACT_INVALID', 'Метод не соответствует типу L4')
    expected_type = TwinRunResult if method == 'generate' else SyntheticDataset
    if not isinstance(source, expected_type):
        raise PlannerError('SCIENCE_INPUT_INVALID', 'Неверный тип входа научного модуля')
    finite_science_payload(source, code='1150_SCIENCE_INPUT_INVALID')
    if method == 'generate':
        seed = options.get('seed', args[0] if args else None)
        if type(seed) is not int or seed < 0:
            raise PlannerError('SCIENCE_SEED_INVALID', 'Передайте неотрицательный целый seed')
        capabilities = engine.spec.capabilities
        if capabilities.get('instrument_selection') is True and (
                'instrument_selection' in source.provenance or capabilities.get('standalone_observation') is not True):
            from planner.domain.simulation.science import checked_instrument_selection
            checked_instrument_selection(source, engine_id=engine.spec.plugin_id)
    else:
        _validate_schema(schema, source)
    supplied = source.clone()
    identity = science_identity(supplied)
    check_budget()
    result = (caller or getattr(engine, method))(supplied, *args, **options)
    check_budget()
    if science_identity(supplied) != identity:
        raise PlannerError('SCIENCE_INPUT_CHANGED', 'Внешний L4 изменил переданный вход')
    if method == 'generate':
        result = checked_observations(result, source)
        _validate_schema(schema, result)
    else:
        result = checked_inference(result, source)
    result.provenance['l4_call'] = {'schema_version': 'science-call-1.0',
        'engine': engine.spec.to_dict(), 'input_identity': identity,
        'method': method, 'options': deepcopy(options), **({'seed': seed} if method == 'generate' else {})}
    finite_science_payload(result)
    return result
