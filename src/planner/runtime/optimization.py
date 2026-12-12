"""Общий вызов внешнего L1: объявленные параметры, режимы и форма результата."""
import inspect
import json
import random
from copy import deepcopy
from pathlib import Path

import numpy as np

from jsonschema import Draft202012Validator, SchemaError, ValidationError

from planner.domain import PlanEvaluation
from planner.domain.mission.objectives import checked_evaluation, objective_units
from planner.domain.mission.optimization import validate_optimization_result
from planner.errors import PlannerError
from planner.runtime.provenance import evaluation_input_manifest, software_manifest
from planner.storage.local_project_store import atomic_json, digest

MODES = {'pareto', 'extrema', 'sensitivity'}
RESERVED = {'intent', 'variables', 'configurations', 'evaluator', 'directory',
            'mode', 'control', 'progress', 'compute_budget'}


class EvaluationCache:
    """Каждая полная оценка хранится отдельно; ключ учитывает seeds, sources, engines."""

    def __init__(self, root, *, versions=None, input_provider=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.versions = software_manifest() if versions is None else deepcopy(versions)
        self.input_provider = input_provider or evaluation_input_manifest

    def evaluate(self, intent, evaluator):
        """Повторный кандидат не запускает SOAP или синтез, если версии идентичны."""
        objective_units(intent.scenario)
        provider = getattr(evaluator, 'evaluation_inputs', self.input_provider)
        inputs = provider(intent)
        if 'evaluation_inputs' in self.versions and self.versions['evaluation_inputs'] != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оптимизации')
        key = digest({"intent": intent.to_dict(), "versions": self.versions, "inputs": inputs})
        path = self.root / f"{key}.json"
        if path.exists():
            payload = json.loads(path.read_text())
            if digest(payload["evaluation"]) != payload["sha256"]:
                raise PlannerError("CACHE_CORRUPTED", "Повреждена сохранённая оценка")
            return checked_evaluation(PlanEvaluation.from_dict(payload["evaluation"]), intent.scenario), key
        # pymoo 0.6.1.5 использует global RNG. Domain evaluator не должен менять
        # генетическую траекторию, даже если сторонний simulator использует numpy.
        numpy_state, python_state = np.random.get_state(), random.getstate()
        try:
            result = evaluator(intent)
        finally:
            np.random.set_state(numpy_state)
            random.setstate(python_state)
        result = checked_evaluation(result, intent.scenario)
        if provider(intent) != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оценки')
        value = result.to_dict()
        atomic_json(path, {"evaluation": value, "sha256": digest(value)})
        return result, key


def optimizer_contract(engine):
    """Проверить объявление до регистрации; схемы принадлежат внешнему модулю."""
    modes = engine.spec.capabilities.get('optimizer_modes')
    if not isinstance(modes, dict) or not modes or set(modes) - MODES:
        raise PlannerError('OPTIMIZER_CONTRACT_INVALID',
                           'Объявите optimizer_modes со схемами поддерживаемых режимов')
    for mode, schema in modes.items():
        method = 'sensitivity' if mode == 'sensitivity' else 'optimize'
        if not callable(getattr(engine, method, None)):
            raise PlannerError('OPTIMIZER_CONTRACT_INVALID', 'Отсутствует объявленный метод', method=method)
        if not isinstance(schema, dict) or schema.get('type') != 'object':
            raise PlannerError('OPTIMIZER_CONTRACT_INVALID', 'Параметрам режима нужна схема JSON object', mode=mode)
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as error:
            raise PlannerError('OPTIMIZER_CONTRACT_INVALID', 'Неверная схема параметров', mode=mode) from error
        if set(schema.get('properties', {})) & RESERVED:
            raise PlannerError('OPTIMIZER_CONTRACT_INVALID', 'Параметры не могут подменять контекст операции', mode=mode)
    return modes


def optimizer_parameters(attributes, schema):
    """JSON-параметры и прежние generations/population без скрытого конфликта."""
    if set(attributes) - {'mode', 'variables', 'configurations', 'parameters',
                          'generations', 'population', 'compute_budget'}:
        raise PlannerError('OPTIMIZER_PARAMETERS_INVALID', 'Параметры алгоритма передаются в parameters')
    parameters = attributes.get('parameters', {})
    if not isinstance(parameters, dict) or any(not isinstance(key, str) for key in parameters):
        raise PlannerError('OPTIMIZER_PARAMETERS_INVALID', 'parameters должен быть JSON объектом')
    parameters = deepcopy(parameters)
    for key in ('generations', 'population'):
        if key in attributes:
            if key in parameters and (parameters[key] != attributes[key] or type(parameters[key]) is not type(attributes[key])):
                raise PlannerError('OPTIMIZER_PARAMETERS_CONFLICT', 'Два разных значения параметра', parameter=key)
            parameters[key] = attributes[key]
    if set(parameters) & RESERVED:
        raise PlannerError('OPTIMIZER_PARAMETERS_INVALID', 'Параметры не могут подменять контекст операции')
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(parameters):
            pass
        Draft202012Validator(schema).validate(parameters)
    except (TypeError, ValueError, ValidationError) as error:
        raise PlannerError('OPTIMIZER_PARAMETERS_INVALID', 'Параметры не соответствуют объявленной схеме') from error
    return parameters


def validate_optimizer_request(engine, attributes):
    """Дешёвая проверка одного запроса для MSB, enqueue и вызова вычислителя."""
    modes = optimizer_contract(engine)
    mode = attributes.get('mode', 'pareto')
    if not isinstance(mode, str) or mode not in modes:
        raise PlannerError('OPTIMIZER_MODE_UNAVAILABLE', 'Вычислитель не поддерживает этот режим', mode=mode)
    parameters = optimizer_parameters(attributes, modes[mode])
    field = 'configurations' if mode == 'sensitivity' else 'variables'
    if not isinstance(attributes.get(field), list) or not attributes[field]:
        raise PlannerError('OPTIMIZER_INPUT_INVALID', 'Нужен непустой список входов режима', field=field)
    opposite = 'variables' if mode == 'sensitivity' else 'configurations'
    if opposite in attributes:
        raise PlannerError('OPTIMIZER_INPUT_INVALID', 'Вход не относится к выбранному режиму', field=opposite)
    return mode, field, parameters


def run_optimizer(engine, intent, attributes, evaluator, directory, *, control=None, progress=None):
    """Запустить выбранный метод и проверить ответ до сохранения OptimizationResult."""
    mode, field, parameters = validate_optimizer_request(engine, attributes)
    method = getattr(engine, 'sensitivity' if mode == 'sensitivity' else 'optimize')
    kwargs = dict(parameters, control=control, progress=progress)
    if mode != 'sensitivity':
        kwargs['mode'] = mode
    arguments = (intent, deepcopy(attributes[field]), evaluator, directory)
    try:
        inspect.signature(method).bind(*arguments, **kwargs)
    except (TypeError, ValueError) as error:
        raise PlannerError('OPTIMIZER_CONTRACT_INVALID', 'Метод не принимает объявленный интерфейс') from error
    if control:
        control()
    result = method(*arguments, **kwargs)
    validate_optimization_result(result, intent.scenario, mode)
    return result
