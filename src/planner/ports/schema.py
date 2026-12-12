"""Local JSON schemas for installed plugins and finite scientific records."""

import json
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator
from referencing import Registry

from planner.errors import PlannerError


@lru_cache(maxsize=32)
def packaged_validator(package, name):
    schema = json.loads(files(package).joinpath('schemas', name + '.json').read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=Registry())


def validate_record(value, validator, *, code, invalid_json, invalid_schema, all_paths=False):
    """Stream the JSON check so an episode does not require a second full copy in memory."""
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
            pass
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
        json.dumps(value, allow_nan=False)
        error = next(validator.iter_errors(value), None)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError(code, invalid_json) from error
    if error is not None:
        raise PlannerError(code, invalid_schema, path=list(error.absolute_path), reason=error.message)
