"""Provider contract checks for an external package's own tests.

Inputs and physical reference assertions belong to that package. These helpers
exercise the public MSB route and lifecycle; they contain no experiment recipes.
They execute real calls, so use bounded inputs and the usual resource guard.
"""

import json

from msb_arch import Manipulator

from mission_planner.app.registry import EngineRegistry
from mission_planner.domain import Entity
from mission_planner.errors import PlannerError
from mission_planner.ports.execution_context import EngineContext
from mission_planner.ports.operation import portable


def assert_operation_contract(planner, operation, subject, *, attributes=None, verify):
    """Check admission, portable normalization, MSB execution and a physical reference.

    ``verify(result)`` must assert the provider's expected quantities, units,
    tolerances and applicability. UNKNOWN/incomplete results can be valid test
    cases; this helper never equates a successful call with valid science.
    """
    attributes = {} if attributes is None else attributes
    before = planner.project.fingerprint()
    normalized = planner.validate_request(operation, subject, attributes)
    restored = json.loads(json.dumps(portable(normalized), allow_nan=False))
    assert planner.validate_request(operation, subject, restored) == normalized
    assert planner.project.fingerprint() == before, 'Admission changed the project'
    descriptor = planner.operation_catalogue.resolve(operation, normalized)
    assert descriptor.id in planner.operation_catalogue.describe(), 'Operation is absent from the common catalogue'
    result = getattr(planner, operation)(subject, **normalized)
    if isinstance(result, Entity):
        serialized = json.loads(json.dumps(result.to_dict(), allow_nan=False))
        assert type(result).from_dict(serialized).fingerprint() == result.fingerprint()
    else:
        json.dumps(portable(result), allow_nan=False)
    if descriptor.side_effect_class == 'read':
        assert planner.project.fingerprint() == before, 'Read-only provider changed the project'
    verify(result)
    return result


def assert_request_rejected(planner, operation, subject, attributes, *, code, execute=False, unchanged=True):
    """Check a negative input or output case and retain the exact error classification.

    By default only admission runs. ``execute=True`` also exercises a deliberately
    broken provider's output contract. For a composite call which legitimately
    retains valid intermediate results, pass ``unchanged=False`` and assert those
    publications separately. An invalid final result must never become a success.
    """
    before = planner.project.fingerprint()
    if execute:
        response = planner.process_request({'operation': operation, 'obj': subject, 'attributes': attributes})
        assert not response.ok, f'{operation} accepted the negative output case ({code})'
        assert str(response.error).partition(':')[0] == code, f'Expected {code}, received {response.error}'
    else:
        try:
            planner.validate_request(operation, subject, attributes)
        except PlannerError as error:
            assert error.code == code, f'Expected {code}, received {error.code}: {error}'
        else:
            raise AssertionError(f'{operation} accepted the negative contract case ({code})')
    if unchanged:
        assert planner.project.fingerprint() == before, 'Rejected request changed the project'


def assert_factory_isolated(factory, project):
    """Verify independent instances, declared identity and close without sharing a Planner."""
    contexts = [EngineContext(project=type(project).from_dict(project.to_dict())) for _ in range(2)]
    registries = [EngineRegistry(plugins=(), context=context) for context in contexts]
    try:
        for registry in registries:
            registry.register_factory(factory)
        first, second = [registry.get(factory.kind, factory.plugin_id) for registry in registries]
        assert first is not second
        for engine in (first, second):
            assert not any(isinstance(value, Manipulator) for value in getattr(engine, '__dict__', {}).values()), \
                'Engine retains a live Manipulator; use EngineContext'
        assert first.spec.to_dict() == second.spec.to_dict(), 'Same inputs produced different declarations'
        contexts[0].close()
        assert registries[1].get(factory.kind, factory.plugin_id) is second
        return factory.provenance()
    finally:
        for context in contexts:
            context.close()
