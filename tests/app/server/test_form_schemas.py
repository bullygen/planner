"""The RJSF view preserves the backend's schema assertions and literal payloads."""

from copy import deepcopy

from aps_app.projects.catalogue.forms import browser_schema
from jsonschema import Draft7Validator, Draft202012Validator


def test_tuple_and_dependency_translation_preserves_2020_validation():
    schema = {'type': 'object', 'properties': {
        'position': {'type': 'array', 'prefixItems': [{'type': 'number', 'minimum': 0}, {'type': 'string'}],
                     'items': False, 'minItems': 2},
        'enabled': {'type': 'boolean'}, 'threshold': {'type': 'number'}},
        'dependentRequired': {'enabled': ['threshold']},
        'dependentSchemas': {'enabled': {'properties': {'threshold': {'minimum': 1}}}}}
    original = deepcopy(schema)
    adapted, unsupported = browser_schema(schema)
    assert not unsupported and schema == original
    Draft7Validator.check_schema(adapted)
    examples = [{'position': [2, 'm']}, {'position': [-1, 'm']}, {'position': [2]}, {'position': [2, 'm', 5]},
                {'position': ['2', 'm']}, {'enabled': True}, {'enabled': True, 'threshold': 0},
                {'enabled': True, 'threshold': 3}, {'threshold': 0}]
    for value in examples:
        assert Draft7Validator(adapted).is_valid(value) == Draft202012Validator(schema).is_valid(value), value


def test_literal_data_is_not_rewritten_and_unknown_assertions_are_not_silently_ignored():
    literal = {'prefixItems': [{'type': 'string'}], 'items': False, 'dependentRequired': {'x': ['y']}}
    schema = {'const': literal, 'default': literal, 'examples': [literal], 'x-options-from': literal}
    adapted, unsupported = browser_schema(schema)
    assert adapted == schema and not unsupported
    for key, value in [('unevaluatedProperties', False), ('maxContains', 1), ('$dynamicRef', '#recursive')]:
        _, unsupported = browser_schema({'type': 'object', 'properties': {'nested': {key: value}}})
        assert key in unsupported
