"""Editable Python for a physical world, including a sketch with unfinished fields."""
import ast
from copy import deepcopy
import json
from pathlib import Path
import re

from planner.domain import MissionProject
from planner.authoring import MountedReceiver
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, system_product


_ROWS = {'component': 'components', 'mount': 'mounts', 'connect': 'connections', 'bind': 'model_bindings',
         'observe': 'observations', 'transfer': 'transfers', 'condition': 'state_conditions', 'constraint': 'constraints'}
_BASE = ('components', 'mounts', 'connections', 'observations', 'transfers')
_TECHNICAL = re.compile(r'(?:sha256|digest|fingerprint|passport|(?:^|_)(?:hash|version|revision|commit)s?(?:_|$))', re.I)
_OPAQUE = re.compile(r'(?:\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b|(?<![a-z0-9.])[\da-f]{16,64}(?![a-z0-9.])|[_-][\da-f]{8,}(?:\b|_))', re.I)


class WorldSketch:
    """Place objects and tasks first. Call build() when the physical fields are complete."""

    def __init__(self, name=None, *, inputs=None):
        if isinstance(inputs, (str, Path)):
            inputs = json.loads(Path(inputs).read_text(encoding='utf-8'))
        inputs = inputs or {}
        self.name = name if name is not None else inputs.get('world_name', '')
        self.project = MissionProject.from_dict({'type':'MissionProject', 'name':'experiment', 'items':deepcopy(inputs.get('items', {}))})
        self._saved = inputs.get('world_fields', [])
        self.definition = {'schema_version': SYSTEM_FORMAT, **{key: [] for key in _BASE}}

    def saved(self, index):
        """Read a field stored with the original input models."""
        return deepcopy(self._saved[index])

    def settings(self, **fields):
        self.definition.update(fields)

    def component(self, **fields):
        self.definition['components'].append(fields)

    def bind(self, **fields):
        self.definition.setdefault('model_bindings', []).append(fields)

    def mount(self, **fields):
        self.definition['mounts'].append(fields)

    def connect(self, **fields):
        self.definition['connections'].append(fields)

    def observe(self, *, exposure=None, **fields):
        if exposure is not None:
            from astropy import units as u
            fields['duration_s'] = exposure.to_value(u.s) if isinstance(exposure, u.Quantity) else exposure
        self.definition['observations'].append(fields)

    def transfer(self, **fields):
        self.definition['transfers'].append(fields)

    def condition(self, **fields):
        self.definition.setdefault('state_conditions', []).append(fields)

    def constraint(self, **fields):
        self.definition.setdefault('constraints', []).append(fields)

    def receiver(self, name):
        """Use the receiver on the physical input selected by its component binding."""
        binding, = [b for b in self.definition.get('model_bindings', []) if b.get('component_id') == name
                    and str(b.get('object_id', '')).startswith('instrument:')]
        native = binding['object_id'].split(':', 1)[1]
        model = self.project.get_item(binding['input_ref'])
        if model is None:
            raise ValueError(f'Требуется исходная модель для прибора «{name}»')
        return MountedReceiver(name, native, model, self, 'instrument')

    def build(self):
        return system_product(self.name, self.definition)


def _expression(value, stored):
    def save(item):
        stored.append(item)
        return f'world.saved({len(stored)-1})'

    if isinstance(value, dict):
        private = {k:v for k,v in value.items() if _TECHNICAL.search(k) or _OPAQUE.search(k)}
        parts = ['**' + save(private)] if private else []
        parts.extend(f'{k!r}: {_expression(v, stored)}' for k,v in value.items() if k not in private)
        return '{' + ', '.join(parts) + '}'
    if isinstance(value, list):
        return '[' + ', '.join(_expression(x, stored) for x in value) + ']'
    if isinstance(value, str) and _OPAQUE.search(value):
        return save(value)
    return repr(value)


def _call(method, fields, stored):
    import keyword
    args = []
    rest = {}
    for key, value in fields.items():
        if not key.isidentifier() or keyword.iskeyword(key) or _TECHNICAL.search(key) or _OPAQUE.search(key):
            rest[key] = value
        elif method == 'observe' and key == 'duration_s' and type(value) in (float, int):
            args.append(f'exposure={value!r} * u.s')
        else:
            args.append(f'{key}={_expression(value, stored)}')
    if rest:
        args.append('**' + _expression(rest, stored))
    return '    world.' + method + '(\n        ' + ',\n        '.join(args) + ',\n    )'


def render_world(entity, models):
    """Return a portable world.py and its bound models. No user Python is executed."""
    data = entity['data']
    stored = []
    rows = {plural:method for method,plural in _ROWS.items()}
    body = []
    for key, value in data.items():
        if key == 'schema_version':
            continue
        if key in rows and isinstance(value, list) and all(isinstance(row, dict) for row in value):
            body.extend(_call(rows[key], row, stored) for row in value)
            if value or key in _BASE:
                continue
        body.append(_call('settings', {key:value}, stored))
    physical_inputs = {'type':'MissionProject', 'name':'experiment', 'items':models,
                       'world_fields':stored, 'world_name':entity['name']}
    sketch = WorldSketch(entity['name'], inputs=physical_inputs)
    sketch.definition = data
    for binding in data.get('model_bindings', []):
        if not str(binding.get('object_id', '')).startswith('instrument:'):
            continue
        name = binding.get('component_id')
        try:
            sefd = sketch.receiver(name).sefd
        except (ValueError, KeyError, AttributeError):
            continue  # An unbound draft or a model without a calibrated radiometer.
        body.append(f'    world.receiver({_expression(name, stored)}).sefd = {float(sefd.value)!r} * u.Jy')
    args = [] if _OPAQUE.search(entity['name']) else [repr(entity['name'])]
    needed = bool(models or stored or not args)
    if needed:
        args.append('inputs=Path(__file__).with_name("physical_inputs.json")')
    lines = (['from pathlib import Path'] if needed else []) + ['from astropy import units as u',
        'from planner.world_source import WorldSketch', '', '', 'def make_world():',
        '    world = WorldSketch(' + ', '.join(args) + ')', *body, '    return world', '', '',
        'if __name__ == "__main__":', '    world = make_world()', '']
    return {'source_text':'\n'.join(lines), 'physical_inputs':physical_inputs, 'needs_inputs':needed}


def _value(node, sketch):
    from astropy import units as u
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and ast.unparse(node.func) == 'world.saved':
        if len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant) and type(node.args[0].value) is int:
            return sketch.saved(node.args[0].value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and isinstance(node.right, ast.Attribute):
        value = ast.literal_eval(node.left)
        if type(value) in (float, int) and isinstance(node.right.value, ast.Name) and node.right.value.id == 'u':
            return value * u.Unit(node.right.attr)
    if isinstance(node, ast.Dict):
        result = {}
        for key, value in zip(node.keys, node.values):
            if key is None:
                result.update(_value(value, sketch))
            else:
                result[ast.literal_eval(key)] = _value(value, sketch)
        return result
    if isinstance(node, ast.List):
        return [_value(x, sketch) for x in node.elts]
    return ast.literal_eval(node)


def read_world_source(text, entity, models):
    """Read declarations inside make_world without importing or calling a user's functions."""
    inputs = render_world(entity, models)['physical_inputs']
    sketch = WorldSketch(entity['name'], inputs=inputs)
    tree = ast.parse(text)
    function, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'make_world']
    first, *statements, last = function.body
    if not (isinstance(first, ast.Assign) and [ast.unparse(x) for x in first.targets] == ['world']
            and isinstance(first.value, ast.Call) and ast.unparse(first.value.func) == 'WorldSketch'
            and isinstance(last, ast.Return) and ast.unparse(last.value) == 'world'):
        raise ValueError('Ожидается функция make_world с объектом WorldSketch')
    if first.value.args:
        name, = first.value.args
        sketch.name = ast.literal_eval(name)
        if not isinstance(sketch.name, str):
            raise ValueError('Укажите название мира')
    for stmt in statements:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == 'world' and call.func.attr in (*_ROWS, 'settings') and not call.args:
                fields = {}
                for key in call.keywords:
                    if key.arg is None:
                        fields.update(_value(key.value, sketch))
                    else:
                        fields[key.arg] = _value(key.value, sketch)
                getattr(sketch, call.func.attr)(**fields)
                continue
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
            if isinstance(target, ast.Attribute) and target.attr == 'sefd' and isinstance(target.value, ast.Call) and ast.unparse(target.value.func) == 'world.receiver' and not target.value.keywords:
                name, = target.value.args
                sketch.receiver(_value(name, sketch)).sefd = _value(stmt.value, sketch)
                continue
        raise ValueError('Для вычисляемого Python используйте подготовку входов в IDE')
    for name in _ROWS.values():
        rows = sketch.definition.get(name, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError(f'Поле {name} должно содержать список объектов')
    components = sketch.definition['components']
    if any(not isinstance(row.get('id'), str) or not isinstance(row.get('roles', []), list) for row in components):
        raise ValueError('Укажите имя и роли каждого объекта мира')
    if len({row['id'] for row in components}) != len(components):
        raise ValueError('Названия объектов мира должны различаться')
    changed = {name:sketch.project.get_item(name).to_dict() for name in models
               if sketch.project.get_item(name).to_dict() != models[name]}
    return {'world':{**entity, 'name':sketch.name, 'data':sketch.definition}, 'models':changed}


def refresh_world_source(previous, generated):
    """Replace the board's declaration and keep the author's comments and other functions."""
    from io import StringIO
    from tokenize import COMMENT, generate_tokens

    def declaration(source):
        matches = [node for node in ast.parse(source).body
                   if isinstance(node, ast.FunctionDef) and node.name == 'make_world']
        if len(matches) != 1:
            raise ValueError('Укажите одну функцию make_world')
        return matches[0]

    old = declaration(previous)
    new = declaration(generated)
    before = previous.splitlines(keepends=True)
    after = generated.splitlines(keepends=True)
    notes = [token.string for token in generate_tokens(StringIO(previous).readline)
             if token.type == COMMENT and old.lineno <= token.start[0] <= old.end_lineno]
    replacement = after[new.lineno - 1:new.end_lineno - 1]
    replacement.extend('    ' + note + '\n' for note in notes)
    replacement.append(after[new.end_lineno - 1])
    before[old.lineno - 1:old.end_lineno] = replacement
    result = ''.join(before)
    if 'Path(__file__)' in generated and 'from pathlib import Path' not in result:
        result = result.replace('from planner.world_source import WorldSketch',
                                'from pathlib import Path\nfrom planner.world_source import WorldSketch', 1)
    return result
