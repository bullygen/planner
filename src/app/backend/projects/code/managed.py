"""Version 1: a literal PipelineDefinition.from_dict declaration in Python.

LibCST preserves neighboring user code and comments. This module never imports,
evaluates or executes the submitted program. Only a marked literal is projected.
"""

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pprint import pformat

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from planner.domain import PipelineDefinition
from planner.errors import PlannerError
from planner.domain.content import digest

BEGIN = '# aps:workflow begin v1'
END = '# aps:workflow end'
MAX_BYTES = 512 * 1024
MAX_NODES = 25000


def source_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def fail(message, code='1270_SOURCE_GRAMMAR'):
    raise PlannerError(code, message)


class Budget(cst.CSTVisitor):
    def __init__(self):
        self.count = self.depth = 0

    def on_visit(self, node):
        self.count += 1
        self.depth += 1
        if self.count > MAX_NODES or self.depth > 120:
            fail('Исходник превышает структурный предел редактора', '1277_SOURCE_LIMIT')
        return True

    def on_leave(self, node):
        self.depth -= 1


class Comments(cst.CSTVisitor):
    def __init__(self):
        self.values = []

    def visit_Comment(self, node):
        self.values.append(node.value)


def comments(node):
    visitor = Comments()
    node.visit(visitor)
    return visitor.values


def orphaned_comments(original, replacement):
    """Keep author comments when a replacement drops the node that carried them."""
    missing = Counter(comments(original)) - Counter(comments(replacement))
    return [cst.EmptyLine(comment=cst.Comment(text)) for text in missing.elements()]


def literal(node, depth=0):
    if depth > 48:
        fail('Слишком глубокая декларация', '1277_SOURCE_LIMIT')
    if isinstance(node, cst.Dict):
        result = {}
        for element in node.elements:
            if not isinstance(element, cst.DictElement):
                fail('Распаковка словаря не является декларативным значением')
            key = literal(element.key, depth + 1)
            if not isinstance(key, str) or key in result:
                fail('Ключи должны быть уникальными строками')
            result[key] = literal(element.value, depth + 1)
        return result
    if isinstance(node, cst.List):
        if any(not isinstance(item, cst.Element) for item in node.elements):
            fail('Распаковка списка не поддерживается')
        return [literal(item.value, depth + 1) for item in node.elements]
    if isinstance(node, (cst.SimpleString, cst.ConcatenatedString)):
        value = node.evaluated_value
        if not isinstance(value, str):
            fail('Байтовые строки не входят в JSON-контракт')
        return value
    if isinstance(node, (cst.Integer, cst.Float)):
        value = node.evaluated_value
        if isinstance(value, float) and not math.isfinite(value):
            fail('Нужны конечные числа')
        return value
    if isinstance(node, cst.Name) and node.value in {'True', 'False', 'None'}:
        return {'True': True, 'False': False, 'None': None}[node.value]
    if isinstance(node, cst.UnaryOperation) and isinstance(node.operator, (cst.Minus, cst.Plus)):
        value = literal(node.expression, depth + 1)
        if type(value) in (int, float):
            return -value if isinstance(node.operator, cst.Minus) else value
    fail('В управляемой декларации разрешены только JSON-подобные литералы Python')


@dataclass
class Parsed:
    text: str
    module: cst.Module
    assignment: cst.Assign
    expression: cst.Dict
    entity: dict
    source_map: dict
    opaque_ranges: list

    def document(self):
        return {'format_id': 'aps-workflow-source-1.0', 'source_text': self.text,
                'source_hash': source_hash(self.text), 'entity_hash': digest(self.entity),
                'entity': self.entity, 'source_map': self.source_map, 'opaque_ranges': self.opaque_ranges}


def parse_module(text, *, path=None):
    try:
        module = cst.parse_module(text)
        module.visit(Budget())
    except (cst.ParserSyntaxError, cst.CSTValidationError, RecursionError, ValueError) as error:
        raise PlannerError('SOURCE_SYNTAX', 'Python содержит синтаксическую ошибку',
                           file=path, line=getattr(error, 'editor_line', None), column=getattr(error, 'editor_column', None),
                           expected='Корректный модуль Python', actual=type(error).__name__) from error
    return module


def parse(text):
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_BYTES:
        fail('Исходник должен быть текстом не более 512 KiB', '1277_SOURCE_LIMIT')
    module = parse_module(text, path='workflow.py')
    wrapper = MetadataWrapper(module, unsafe_skip_copy=True)
    positions = wrapper.resolve(PositionProvider)
    markers = []
    class Markers(cst.CSTVisitor):
        def visit_Comment(self, node):
            if node.value in {BEGIN, END}:
                markers.append((node.value, positions[node].start.line))
    module.visit(Markers())
    if len(markers) != 2 or [value for value, _ in markers] != [BEGIN, END]:
        fail('Нужен один диапазон aps:workflow begin v1 / end')
    start, stop = markers[0][1], markers[1][1]
    # Markers must occupy whole lines; strings or inline comments cannot claim code.
    lines = text.splitlines()
    if lines[start - 1] != BEGIN or lines[stop - 1] != END:
        fail('Границы управляемого диапазона должны находиться на отдельных строках без отступа')
    statements = [node for node in module.body if start < positions[node].start.line < stop]
    if len(statements) != 1 or positions[statements[0]].end.line >= stop:
        fail('В управляемом диапазоне нужно одно присваивание workflow')
    statement = statements[0]
    if (not isinstance(statement, cst.SimpleStatementLine) or len(statement.body) != 1
            or not isinstance(statement.body[0], cst.Assign)):
        fail('Нужно присваивание workflow = PipelineDefinition.from_dict({...})')
    assignment = statement.body[0]
    if (len(assignment.targets) != 1 or not isinstance(assignment.targets[0].target, cst.Name)
            or assignment.targets[0].target.value != 'workflow'):
        fail('Имя управляемой декларации — workflow')
    call = assignment.value
    if (not isinstance(call, cst.Call) or not isinstance(call.func, cst.Attribute)
            or not isinstance(call.func.value, cst.Name) or call.func.value.value != 'PipelineDefinition'
            or call.func.attr.value != 'from_dict' or len(call.args) != 1 or call.args[0].keyword
            or call.args[0].star or not isinstance(call.args[0].value, cst.Dict)):
        fail('Нужен прямой вызов PipelineDefinition.from_dict с одним литеральным словарём')
    expression = call.args[0].value
    value = literal(expression)
    if value.get('type') != 'PipelineDefinition' or not isinstance(value.get('name'), str) or not value['name']:
        fail('Декларация должна содержать именованную PipelineDefinition')
    try:
        entity = PipelineDefinition.from_dict(value).to_dict()
    except Exception as error:
        raise PlannerError('SOURCE_ENTITY_INVALID', 'Декларация не соответствует PipelineDefinition') from error
    source_map = {}
    steps = next((element.value for element in expression.elements if literal(element.key) == 'steps'), None)
    if not isinstance(steps, cst.Dict):
        fail('Нужен словарь именованных steps')
    for element in steps.elements:
        identity = literal(element.key)
        position = positions[element.value]
        source_map[identity] = {'start': [position.start.line, position.start.column],
                                'end': [position.end.line, position.end.column], 'source_hash': source_hash(text)}
    opaque = []
    for node in module.body:
        if node is statement:
            continue
        code = module.code_for_node(node).strip()
        if code == 'from planner.domain import PipelineDefinition':
            continue
        position = positions[node]
        opaque.append({'start': [position.start.line, position.start.column],
                       'end': [position.end.line, position.end.column]})
    return Parsed(text, module, assignment, expression, entity, source_map, opaque)


def expression(value):
    # Validate portability before turning a value into source; repr of arbitrary
    # objects never enters a user program.
    from planner.domain.content import json_bytes
    json_bytes(value)
    return cst.parse_expression(pformat(value, width=96, sort_dicts=False))


def same_literal(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return list(left) == list(right) and all(same_literal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same_literal(a, b) for a, b in zip(left, right))
    return left == right


def patch_literal(node, value, *, keep_key_order=False):
    if same_literal(literal(node), value):
        return node
    if isinstance(node, cst.Dict) and isinstance(value, dict):
        previous = {literal(element.key): element for element in node.elements}
        elements = []
        keys = value.keys()
        if keep_key_order:
            keys = [key for key in previous if key in value] + [key for key in value if key not in previous]
        for key in keys:
            old = previous.get(key)
            item = value[key]
            elements.append(old.with_changes(value=patch_literal(old.value, item, keep_key_order=keep_key_order)) if old else
                            cst.DictElement(expression(key), expression(item)))
        # A former final element can move into the middle when a step is added.
        elements = [item.with_changes(comma=cst.Comma()) if isinstance(item.comma, cst.MaybeSentinel)
                    and index < len(elements) - 1 else item for index, item in enumerate(elements)]
        return node.with_changes(elements=elements)
    if isinstance(node, cst.List) and isinstance(value, list) and len(value) == len(node.elements):
        return node.with_changes(elements=[old.with_changes(value=patch_literal(old.value, item, keep_key_order=keep_key_order))
                                          for old, item in zip(node.elements, value)])
    if isinstance(node, cst.SimpleString) and isinstance(value, str) and node.quote == '"' and not node.prefix:
        return node.with_changes(value=json.dumps(value, ensure_ascii=False).encode('utf-8', 'backslashreplace').decode('utf-8'))
    return expression(value)


def patch(text, entity):
    parsed = parse(text)
    desired = PipelineDefinition.from_dict(entity).to_dict()
    # Do not introduce defaults into an unchanged source spelling.
    if same_literal(parsed.entity, desired):
        return parsed
    replacement = patch_literal(parsed.expression, desired)
    orphaned = orphaned_comments(parsed.expression, replacement)
    class Patch(cst.CSTTransformer):
        def leave_Dict(self, original, updated):
            return replacement if original is parsed.expression else updated

        def leave_SimpleStatementLine(self, original, updated):
            if original.body and original.body[0] is parsed.assignment and orphaned:
                return updated.with_changes(leading_lines=(*updated.leading_lines, *orphaned))
            return updated
    result = parse(parsed.module.visit(Patch()).code)
    if result.entity != desired:
        fail('Обратная правка изменила смысл графа', '1298_SOURCE_ROUNDTRIP')
    return result


def generate(entity):
    declaration = pformat(entity, width=96, sort_dicts=False)
    return parse('from planner.domain import PipelineDefinition\n\n' + BEGIN + '\n'
                 + 'workflow = PipelineDefinition.from_dict(' + declaration + ')\n' + END + '\n')
