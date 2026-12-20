"""Local JSON schemas for installed plugins and finite scientific records."""

import json
import math
from functools import lru_cache
from importlib.resources import files

from planner.errors import PlannerError


@lru_cache(maxsize=128)
def _checked(serialized):
    from jsonschema import Draft202012Validator

    schema = json.loads(serialized)
    Draft202012Validator.check_schema(schema)
    return schema


def check_schema(schema):
    """Cache only successful checks of small declarations. Never cache the data."""
    from jsonschema import Draft202012Validator, SchemaError

    try:
        key = json.dumps(schema, sort_keys=True, allow_nan=False, separators=(',', ':'))
    except (ValueError, TypeError) as error:
        raise SchemaError('Нужна конечная JSON-схема') from error
    if len(key) > 65536 or _checked(key) != schema:
        # A tuple or non-string key may serialize like a different, valid JSON value.
        Draft202012Validator.check_schema(schema)


@lru_cache(maxsize=32)
def packaged_validator(package, name):
    from jsonschema import Draft202012Validator
    from referencing import Registry

    schema = json.loads(files(package).joinpath('schemas', name + '.json').read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=Registry())


def finite_number(value):
    """JSON booleans and numbers too large for a finite float are not measurements."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def checked_repair_limit(value):
    """Бюджет исправления одного плана, включая запрет исправлений при нуле."""
    if type(value) is not int or not 0 <= value <= 100:
        raise PlannerError("REPAIR_LIMIT_INVALID", "Бюджет исправления должен быть целым в [0,100]")
    return value


def _check_json(value):
    """Stream the JSON check so a measurement series needs no second copy in memory."""
    for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
        pass


def validate_record(value, validator, *, code, invalid_json, invalid_schema, all_paths=False):
    try:
        _check_json(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError(code, invalid_json) from error
    errors = validator.iter_errors(value)
    if all_paths:
        paths = []
        reported = set()
        for error in errors:
            path = list(error.absolute_path)
            if error.validator != 'required':
                paths.append(path)
                continue
            # jsonschema reports the parent once per missing key. Read each rule once per object.
            rule = (tuple(path), tuple(error.absolute_schema_path))
            if rule not in reported:
                paths.extend([*path, key] for key in error.validator_value if key not in error.instance)
                reported.add(rule)
        if paths:
            raise PlannerError(code, invalid_schema, paths=paths)
    else:
        first = next(errors, None)
        if first is not None:
            raise PlannerError(code, invalid_schema, path=list(first.absolute_path))


def validate_science_data(value, validator, *, code, invalid_json, invalid_schema):
    """Report the first invalid field and its schema diagnostic for a scientific input."""
    try:
        _check_json(value)
        error = next(validator.iter_errors(value), None)
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError(code, invalid_json) from error
    if error is not None:
        raise PlannerError(code, invalid_schema, path=list(error.absolute_path), reason=error.message)
