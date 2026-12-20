"""Static projection of the outer L1 controller. User Python is never imported here."""

from pprint import pformat

import libcst as cst

from aps_app.projects.code.managed import literal, parse_module, patch_literal
from aps_app.projects.code.project_manifest import fail
from planner.client.population import validate_search
from planner.client.remote import RemoteError

KEY = 'l1_search'


def _declaration(module):
    declarations = [statement for line in module.body if isinstance(line, cst.SimpleStatementLine)
                    for statement in line.body if isinstance(statement, cst.Assign)
                    and any(isinstance(t.target, cst.Name) and t.target.value == 'L1_SEARCH' for t in statement.targets)]
    if not declarations:
        return None
    if len(declarations) != 1 or len(declarations[0].targets) != 1:
        fail('Нужно одно объявление L1_SEARCH')
    return declarations[0]


def has_search(text):
    return _declaration(parse_module(text)) is not None


def _function(module):
    matches = [node for node in module.body if isinstance(node, cst.FunctionDef) and node.name.value == 'next_population']
    if (len(matches) != 1 or matches[0].decorators or matches[0].asynchronous
            or len(matches[0].params.params) != 1 or matches[0].params.params[0].default is not None
            or matches[0].params.posonly_params or matches[0].params.kwonly_params):
        fail('Объявите одну функцию def next_population(rows) для нового поколения L1')
    return matches[0]


def _algorithm(text):
    if not isinstance(text, str):
        fail('Укажите функцию выбора следующей популяции')
    module = parse_module(text)
    if len(module.body) != 1:
        fail('Блок алгоритма содержит только функцию next_population')
    return _function(module)


def _settings(search):
    return {key: value for key, value in search.items() if key != 'algorithm'}


def project(module, entity):
    """Only an explicit L1_SEARCH opts into ownership of the function."""
    assignment = _declaration(module)
    if assignment is None:
        return
    settings = literal(assignment.value)
    if not isinstance(settings, dict) or set(settings) - {'variables', 'metrics', 'initial', 'generations', 'execution_kind'}:
        fail('Проверьте поля L1_SEARCH')
    try:
        validate_search(entity['steps'], **settings)
    except TypeError:
        fail('Укажите variables, metrics и initial в L1_SEARCH')
    except RemoteError as error:
        fail(str(error))
    function = _function(module)
    algorithm = module.code_for_node(function.with_changes(leading_lines=[])).strip()
    entity['provenance'][KEY] = dict(settings, algorithm=algorithm)


def emit(entity):
    search = entity.get('provenance', {}).get(KEY)
    if search is None:
        return ''
    _algorithm(search.get('algorithm'))
    return '\n\nL1_SEARCH = ' + pformat(_settings(search), sort_dicts=False) + '\n\n\n' + search['algorithm']


def metadata(entity):
    result = dict(entity.get('provenance', {}))
    result.pop(KEY, None)
    result.pop('python_return', None)
    return result


def revise(text, previous, desired):
    before, after = (item.get('provenance', {}).get(KEY) for item in (previous, desired))
    if before == after:
        return text
    if after is None:
        fail('Удалите L1_SEARCH в IDE, чтобы сохранить свой алгоритм')
    module = parse_module(text)
    assignment = _declaration(module)
    if assignment is None:
        if any(isinstance(node, cst.FunctionDef) and node.name.value == 'next_population' for node in module.body):
            fail('Сначала свяжите существующую функцию next_population с L1_SEARCH в IDE')
        return emit(desired).strip() + '\n' if not text.strip() else text.rstrip() + emit(desired) + '\n'
    replacement = patch_literal(assignment.value, _settings(after), keep_key_order=True)
    module = module.deep_replace(assignment.value, replacement)
    if after['algorithm'] != before['algorithm']:
        old = _function(module)
        new = _algorithm(after['algorithm']).with_changes(leading_lines=old.leading_lines)
        module = module.deep_replace(old, new)
    return module.code


def join_study(local, incoming):
    """Add only a generated L1 block to an independent private analysis."""
    import symtable
    from planner.errors import PlannerError

    if not incoming.startswith('L1_SEARCH = '):
        return None
    try:
        module = parse_module(incoming)
        settings = literal(_declaration(module).value)
        if not isinstance(settings, dict):
            return None
        algorithm = module.code_for_node(_function(module).with_changes(leading_lines=[])).strip()
        generated = emit({'provenance': {KEY: dict(settings, algorithm=algorithm)}})
        if incoming.strip() != generated.strip():
            return None
        names = symtable.symtable(local, 'variants.py', 'exec').get_identifiers()
        if 'L1_SEARCH' not in names and 'next_population' not in names:
            return local + '\n\n' + incoming
    except (PlannerError, ValueError, SyntaxError, RecursionError):
        return None
