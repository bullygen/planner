"""Editable Python for a physical world, including a sketch with unfinished fields."""
import ast
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import re

from planner.errors import PlannerError
from planner.domain.content import json_bytes
from planner.domain import MissionProject
from planner.authoring import WorldSketch
from planner.plugins.experiment.experiment_system import rename_references, system_product
from planner.plugins.experiment.world import measurements, program, templates as world_templates
from planner.plugins.experiment.world.files import file_roles, select_file, selected_files, world_headers
from planner.plugins.experiment.world.measurements import apply_screen_dimensions
from planner.plugins.experiment.world.program import edited_models, goal_model, observations

__all__ = [
    "apply_screen_dimensions", "edited_models", "file_roles", "goal_model", "load_world_project", "observations",
    "read_world_source", "refresh_world_source", "rename_references", "render_world",
    "select_file", "selected_files", "shared_telescope", "with_world_inputs", "world_inputs_from_source",
]


_ROWS = {'component': 'components', 'mount': 'mounts', 'connect': 'connections', 'bind': 'model_bindings',
         'observe': 'observations', 'transfer': 'transfers', 'condition': 'state_conditions', 'constraint': 'constraints'}
_TECHNICAL = re.compile(r'(?:^parameter_registry_binding$|^confirmation_ref$|^retrieval_date$|sha256|digest|fingerprint|passport|(?:^|_)(?:hash|version|revision|commit)s?(?:_|$))', re.I)
_OPAQUE = re.compile(r'(?:\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b|(?<![a-z0-9.])[\da-f]{16,64}(?![a-z0-9.])|[_-][\da-f]{8,}(?:\b|_))', re.I)


def load_world_project(entry, *modules):
    """Run trusted neighboring worlds and keep the native models they already built."""
    from runpy import run_path

    project = None
    for filename in modules or ('world.py',):
        sketch = run_path(str(Path(entry).with_name(filename)))['make_world']()
        world = sketch.build()
        if project is None:
            project = sketch.project
        else:
            for model in sketch.project.get_items():
                project.set_item(model.name, model)
        if sketch.additional:
            extra = MissionProject.from_dict({'name': 'experiment', 'items': sketch.additional})
            for item in extra.get_items():
                project.set_item(item.name, item)
        project.set_item(world.name, world)
    return project


def _spectral_expression(key, value):
    if not isinstance(value, list) or len(value) < 4:
        return None
    if key == 'edges_hz' and all(type(v) is float for v in value):
        first, step = value[0],value[1]-value[0]
        if step > 0 and all(first+index*step == item for index,item in enumerate(value)):
            return f'world.frequency_edges(first={first!r} * u.Hz, spacing={step!r} * u.Hz, count={len(value)})'
    if key == 'response' and all(isinstance(row,list) for row in value):
        channels=len(value[0]); width=channels-len(value)+1
        if 0 < width <= channels and channels*len(value)<=65536 and all(len(row)==channels for row in value):
            weights=value[0][:width]
            if (all(type(v) is float for row in value for v in row)
                    and WorldSketch.channel_response(channels=channels,weights=weights)==value):
                return f'world.channel_response(channels={channels}, weights={weights!r})'
    return None

class _SharedFields:
    """Name identical parts of physical models once in the exported Python."""

    def __init__(self, calls, input_files):
        self.counts = Counter()
        self.names = {}
        self.calibrations = {}
        self.input_files = deepcopy(input_files or {})
        self.owner = ''
        self.precedence = {}
        self.lines = []
        self.used = {'world', 'u', 'Path', 'WorldSketch', 'deepcopy'}

        def scan(key, value):
            signature = self.signature(key, value)
            if signature:
                self.counts[signature] += 1
                if self.counts[signature] > 1:
                    return
            if isinstance(value, dict):
                for field, child in value.items():
                    scan(field, child)
            elif isinstance(value, list):
                for child in value:
                    scan('', child)

        for _, _, fields in calls:
            scan('', fields)

    def file_name(self, role, ref):
        if self.input_files.get(role) == ref:
            return role
        name = next((name for name, saved in self.input_files.items() if saved == ref and not _OPAQUE.search(name)), role)
        if name in self.input_files and self.input_files[name] != ref:
            name = f'{self.owner}/{role}'
        if name in self.input_files and self.input_files[name] != ref:
            raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите разные проектные имена для входных файлов', file=name)
        self.input_files[name] = ref
        return name

    @staticmethod
    def signature(key, value, *, required=False):
        if not key or not isinstance(value, (dict, list)):
            return None
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        # Common hardware settings stay editable even if the literal is short.
        setup = ('filenames', 'forces', 'simulation', 'transition', 'observation_contract',
                 'eop', 'mount', 'recording_streams', 'target_quaternion_wxyz')
        if required or len(encoded) >= 180 or key in setup and value:
            return key, encoded

    def declare(self, key, value, stored):
        import keyword

        signature = self.signature(key, value, required=True)
        if signature not in self.names:
            prefix = re.sub(r'\W+', '_', key).strip('_') or 'model_fields'
            if not prefix.isidentifier() or keyword.iskeyword(prefix):
                prefix = 'physical_' + prefix
            name = prefix
            index = 1
            while name in self.used:
                index += 1
                name = f'{prefix}_{index}'
            self.used.add(name)
            self.names[signature] = name
            expr = _expression(value, stored, 4, self, key, reuse=False)
            self.lines.append('    ' + name + ' = ' + expr)
        name = self.names[signature]
        # A Python edit to one receiver or pointing must not mutate another.
        return f'deepcopy({name})' if key in ('mount', 'target_quaternion_wxyz', 'recording_streams', 'eop') else name


def _model_fields(item):
    """Keep editable measurements in Python and bind their supporting records to the named model."""
    fields = deepcopy(item)
    groups = fields.pop('goals', {})
    goals = groups.pop('items', {})
    if fields.get('type') != 'ExperimentIntent':
        _entity_defaults(fields)
        fields['goals'] = {**groups, 'items':{}}
        return fields, goals, {}
    snapshot = fields.pop('snapshot')
    profile = snapshot.pop('profile')
    headers = {}

    def metadata(role, row, keys):
        _entity_defaults(row)
        row.pop('type',None)
        moved = {k:row.pop(k) for k in keys if k in row}
        if moved:
            headers[role] = moved

    metadata('model',fields,('provenance','payload_refs'))
    metadata('snapshot',snapshot,('name','provenance','payload_refs','isactive','goal_reference_fields'))
    metadata('profile',profile,('name','provenance','payload_refs','isactive'))
    metadata('collection',groups,('name','isactive'))
    if profile.get('config')=={}:
        del profile['config']
    kind = snapshot.pop('domain')
    configuration = snapshot.pop('config')
    records = {name: row.pop(key) for name, row, key in measurements.configuration_records(configuration) if key in row}
    if records:
        headers['configuration'] = records
    original_screen=headers.get('model',{}).get('provenance',{}).get('screen')
    screen=measurements.screen(original_screen, configuration, authored=False)
    if screen:
        fields['sunshade']=screen
        for key in screen:
            original_screen.pop(key)
    seed = snapshot.pop('seed')
    if fields.get('seed',42)!=seed:
        fields['model_seed'] = seed
    for key, goal in goals.items():
        _entity_defaults(goal)
        if goal.get('type')=='ObservationGoal':
            del goal['type']
        notes = {name:goal.pop(name) for name in ('provenance','payload_refs') if name in goal}
        if notes:
            headers.setdefault('goals',{})[key] = notes
    return {'name':fields.pop('name'), 'kind':kind, **snapshot, 'engines':profile,
            **fields, 'config':configuration}, goals, headers


def _entity_defaults(row):
    for key, default in {'isactive':True, 'provenance':{}, 'payload_refs':{}, 'blocks':[], 'decisions':{},
                         'initial_schedule':None, 'windows':[], 'observation':'', 'science':''}.items():
        if key in row and row[key] == default:
            del row[key]


def _expression(value, stored, indent=None, shared=None, key='', defaults=None, goal_row=False, reuse=True):
    if reuse and shared and shared.counts[shared.signature(key,value)] > 1:
        return shared.declare(key,value,stored)

    def save(item):
        stored.append(item)
        return f'world.saved({len(stored)-1})'

    nested = indent + 4 if indent is not None else None
    separate_entries = key in ('objects', 'file_refs', 'filenames') and isinstance(value, dict) and len(value) > 1
    def collection(left, parts, right):
        one = left + ', '.join(parts) + right
        if not parts or indent is None or (not separate_entries and '\n' not in one and len(one) + indent < 94):
            return one
        return left + '\n' + ',\n'.join(' ' * nested + part for part in parts) + ',\n' + ' ' * indent + right

    if shared and isinstance(value,dict) and 'registry_id' in value:
        measured = measurements.calibration_source(value, shared.calibrations, indent)
        if measured is not None:
            return measured
    if shared and key=='constraints' and isinstance(value,list) and value:
        pairs = program.precedence_records(value, shared.precedence)
        if pairs is not None:
            fields = program.sequence_fields(value)
            if fields is not None:
                args = [f'{field}={float(item.value)!r} * u.s' if field=='minimum_gap'
                        else f'{field}={_expression(item,stored,nested,shared,field)}'
                        for field,item in fields.items()]
                return collection('world.sequence(', args, ')')
            rendered = []
            for fields in pairs:
                args = [f'{k}={v!r} * u.s' if k in ('minimum_gap','maximum_gap') else f'{k}={v!r}'
                        for k,v in fields.items()]
                rendered.append('world.precedence('+', '.join(args)+')')
            return collection('[', rendered, ']')
    if isinstance(value, dict):
        file_refs = key == 'file_refs' and shared
        parts = ['**' + defaults[0]] if defaults else []
        if defaults:
            value = {k:v for k,v in value.items() if k not in defaults[1]}
        private = {k:v for k,v in value.items() if _TECHNICAL.search(k) or _OPAQUE.search(k)}
        if private:
            parts.append('**' + save(private))
        for key,item in value.items():
            if key in private:
                continue
            if goal_row and key=='duration_s':
                parts.append(f"'exposure': {item!r} * u.s")
                continue
            if file_refs and isinstance(item, dict) and item.get('type') == 'ArtifactRef':
                parts.append(f'{key!r}: world.input_file({shared.file_name(key, item)!r})')
                continue
            expr = _spectral_expression(key,item) if indent is not None else None
            if (indent is not None and key=='value' and value.get('parameter_id')=='sefd'
                    and value.get('unit')=='Jy' and type(item) in (float,int)):
                expr = f'float(({item!r} * u.Jy).to_value(u.Jy))'
            parts.append(f'{key!r}: {expr or _expression(item, stored, nested, shared, key)}')
        return collection('{', parts, '}')
    if isinstance(value, list):
        if len(value)>=5 and type(value[0]) in (int,float) and all(type(item) is type(value[0]) and item==value[0] for item in value[1:]):
            return f'[{value[0]!r}] * {len(value)}'
        if shared and key == 'mounts' and all(isinstance(row, dict) and {'position_m', 'quaternion_wxyz'} <= row.keys() for row in value):
            entries = []
            for row in value:
                pose = {k: row[k] for k in ('position_m', 'quaternion_wxyz')}
                defaults = shared.declare('mount', pose, stored), pose
                entries.append(_expression(row, stored, nested, shared, defaults=defaults))
            return collection('[', entries, ']')
        common = None
        # Distinct sources and surfaces can have equal coordinates or normals.
        if (shared and len(value)>=3 and all(isinstance(row,dict) for row in value)
                and key != 'sources' and 'normal' not in value[0]):
            fields = {k:v for k,v in value[0].items() if k not in ('id','name','parameter_id','value','label')
                      and all(k in row and type(v) is type(row[k]) and row[k]==v for row in value[1:])}
            if len(fields)>=3 or len(fields)==2 and len(value)>=4:
                label = 'calibration' if 'parameter_id' in value[0] else key or 'record'
                common = (shared.declare(label+'_defaults', fields, stored), fields)
        return collection('[', [_expression(x, stored, nested, shared, defaults=common, goal_row=key=='goals') for x in value], ']')
    if isinstance(value, str) and _OPAQUE.search(value):
        return save(value)
    return repr(value)


def _call(method, fields, stored, shared=None):
    import keyword
    args = []
    rest = {}
    for key, value in fields.items():
        if not key.isidentifier() or keyword.iskeyword(key) or _TECHNICAL.search(key) or _OPAQUE.search(key):
            rest[key] = value
        elif method in ('observe','observe_series','goal','goal_series') and key == 'duration_s' and type(value) in (float, int):
            args.append(f'exposure={value!r} * u.s')
        else:
            args.append(f'{key}={_expression(value, stored, 8 if shared is not None or method in {"model", "goal", "goal_series", "observe_goals"} else None, shared, key)}')
    if rest:
        args.append('**' + _expression(rest, stored))
    if not args:
        return '    world.' + method + '()'
    if len(fields) == 1 and not isinstance(next(iter(fields.values())), (dict, list)):
        call = f'    world.{method}({args[0]})'
        if len(call) <= 88 and '\n' not in call:
            return call
    return '    world.' + method + '(\n        ' + ',\n        '.join(args) + ',\n    )'


def _placements(data, models):
    """Emit native placements only if all board components, physical bindings and mounts round-trip."""
    bindings = data.get('model_bindings', [])
    if not bindings or len(bindings) != len(data['components']):
        return None
    sketch = WorldSketch('layout', inputs={'items': models})
    rows = []
    try:
        mounts = {m['instrument_id']: m['carrier_id'] for m in data['mounts']}
        for component, binding in zip(data['components'], bindings):
            identity, native = component['id'], binding['object_id']
            model = binding['input_ref']
            fields = {'model_name': model} if len(models) > 1 else {}
            if native != 'spacecraft':
                role, native = native.split(':', 1)
                if role not in ('station', 'source', 'instrument'):
                    return None
                fields[role] = native
                if role == 'instrument' and mounts[identity] != sketch._carrier_id(model, native):
                    fields['on'] = mounts[identity]
            if identity != native:
                fields['name'] = identity
            sketch.place(**fields)
            generated = sketch.definition['components'][-1]
            if generated.get('title')!=component.get('title'):
                fields['title'] = component['title']
                generated['title'] = fields['title']
            rows.append(fields)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return rows if all(sketch.definition[k]==data[k] for k in ('components','mounts','model_bindings')) else None


def render_world(entity, models, *, explicit_models=False, partial=False, input_files=None):
    """Return a portable world.py and its bound models. No user Python is executed."""
    data = entity['data']
    stored = []
    rows = {plural:method for method,plural in _ROWS.items()}
    body = []
    clock = {key:data[key] for key in ('system_id','epoch_utc','horizon_s') if key in data} if explicit_models else {}
    first = [_call('settings',clock,stored)] if clock else []
    shared = None
    if explicit_models:
        del rows['constraints']  # Render the whole list together to recognize sequences.
        if not partial and isinstance(data.get('mounts'), list) and len(data['mounts']) >= 4:
            del rows['mounts']
        declared = {name:_model_fields(model) for name,model in models.items()}
        configs = {name: fields.get('config') for name, (fields, _, _) in declared.items()}
    else:
        configs = {name: model.get('snapshot', {}).get('config') for name, model in models.items()}
    modes = measurements.receiver_modes(data, configs, extract=explicit_models)
    if explicit_models:
        calls = []
        for model_name, (fields, goals, _) in declared.items():
            for key in ('epoch_utc','horizon_s'):
                if key in clock and fields.get(key)==clock[key]:
                    del fields[key]
            calls.append((model_name, 'model', fields))
            native_goals = [({'goal_key':key, **goal} if key!=goal['name'] else goal) for key,goal in goals.items()]
            for method, fields in program.goal_series(native_goals):
                calls.append((model_name, method, {'model_name':model_name, **fields} if len(models)>1 else fields))
        shared = _SharedFields(calls, input_files or {})
        for shared.owner, method, fields in calls:
            body.append(_call(method, fields, stored, shared))
        shared.owner = entity['name']
    placements = _placements(data,models) if explicit_models else None
    if placements:
        body.extend(_call('place', fields, stored) for fields in placements)
    # WorldSketch initializes collections in a different order than saved projects.
    # Order sections only, retaining the user-defined order of observations and actions.
    for key, value in (sorted(data.items()) if explicit_models else data.items()):
        if key == 'schema_version' or key in clock or placements and key in ('components','mounts','model_bindings'):
            continue
        if key in rows and isinstance(value, list) and all(isinstance(row, dict) for row in value):
            if explicit_models and key in ('observations', 'transfers'):
                value = [dict(sorted(request.items())) for request in value]
            if explicit_models and key=='observations':
                records = program.observations(value, models)
            elif explicit_models and key=='transfers':
                records = program.request_series(value, method='transfer')
            elif explicit_models and not partial and key=='components':
                records = program.components(value)
            elif explicit_models and key=='model_bindings':
                records = program.model_bindings(value)
            else:
                records = ((rows[key], row) for row in value)
            body.extend(_call(method, {k:v for k,v in fields.items() if k!='model_name' or len(models)!=1 or method!='observe_goals'}, stored, shared) for method,fields in records)
            if value or key in WorldSketch.collections:
                continue
        body.append(_call('settings', {key:value}, stored, shared))
    for name, fields in modes.items():
        body.append(_call(f'receiver({_expression(name, stored)}).configure', fields, stored))
    physical_inputs = {'type':'MissionProject', 'name':'experiment', 'items':models,
                       'world_fields':stored, 'world_name':entity['name']}
    if not explicit_models:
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
    if explicit_models:
        physical_inputs['items'] = {}
        if shared.input_files:
            physical_inputs['input_files'] = shared.input_files
        if shared.calibrations:
            physical_inputs['calibrations'] = shared.calibrations
        if shared.precedence:
            physical_inputs['precedence'] = shared.precedence
        physical_inputs['model_headers'] = {n:header for n,(_,_,header) in declared.items() if header}
        standard = {} if partial else system_product(entity['name'], data).to_dict()
        physical_inputs['world_metadata'] = {key:value for key,value in entity.items() if key not in ('data','name') and standard.get(key)!=value}
    name = entity['name'] if args else None
    compact = _compact_inputs(physical_inputs, name)
    if compact:
        args.append('inputs=' + _python_value(compact, 4))
    lines = ['from astropy import units as u', 'from planner import World', '', '', 'def make_world():',
             '    world = World.draft(' + ', '.join(args) + ')', *first, *(shared.lines if shared else []), *body,
             '    return world', '']
    if any('deepcopy(' in line for line in lines):
        lines.insert(0, 'from copy import deepcopy')
    return {'source_text':'\n'.join(lines), 'physical_inputs':physical_inputs}


def _value(node, sketch, names=None):
    from astropy import units as u
    if (isinstance(node, ast.Call) and ast.unparse(node.func) == 'float' and not node.keywords
            and len(node.args) == 1 and isinstance(node.args[0], ast.Call)
            and isinstance(node.args[0].func, ast.Attribute) and node.args[0].func.attr == 'to_value'):
        # Quantity.to_value returns a NumPy scalar. Mirror the native float used by the script.
        node = node.args[0]
    if (isinstance(node, ast.Call) and ast.unparse(node.func) == 'deepcopy' and not node.keywords
            and len(node.args) == 1 and isinstance(node.args[0], ast.Name)):
        node = node.args[0]  # All references to local declarations already return independent values.
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant):
        name, value = ast.unparse(node.func), node.args[0].value
        if name == 'world.saved' and type(value) is int:
            return sketch.saved(value)
        if name == 'world.input_file' and isinstance(value, str):
            return sketch.input_file(value)
    if isinstance(node, ast.Name) and names and node.id in names:
        return deepcopy(names[node.id])
    if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute):
        if ast.unparse(node.func) in ('world.channel_response','world.frequency_edges','world.sequence','world.calibration','world.precedence') and not node.args:
            return getattr(sketch,node.func.attr)(**{key.arg:_value(key.value,sketch,names) for key in node.keywords})
        if (node.func.attr=='to_value' and len(node.args)==1 and not node.keywords and
                isinstance(node.args[0],ast.Attribute) and ast.unparse(node.args[0].value)=='u'):
            return float(_value(node.func.value,sketch,names).to_value(u.Unit(node.args[0].attr)))
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Mult):
        if isinstance(node.left,ast.List) and len(node.left.elts)==1 and isinstance(node.right,ast.Constant):
            value = ast.literal_eval(node.left.elts[0]); count = node.right.value
            if type(value) in (float,int) and type(count) is int and 0<=count<=65536:
                return [value]*count
        unit = node.right
        if isinstance(unit,ast.Call) and ast.unparse(unit.func)=='u.Unit' and len(unit.args)==1 and not unit.keywords:
            value = ast.literal_eval(node.left)
            if type(value) in (int,float):
                return value * u.Unit(ast.literal_eval(unit.args[0]))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and isinstance(node.right, ast.Attribute):
        value = ast.literal_eval(node.left)
        if type(value) in (float, int) and isinstance(node.right.value, ast.Name) and node.right.value.id == 'u':
            return value * u.Unit(node.right.attr)
    if isinstance(node, ast.Dict):
        result = {}
        for key, value in zip(node.keys, node.values):
            if key is None:
                result.update(_value(value, sketch,names))
            else:
                result[ast.literal_eval(key)] = _value(value, sketch,names)
        return result
    if isinstance(node, ast.List):
        return [_value(x, sketch,names) for x in node.elts]
    return ast.literal_eval(node)


def _world_function(tree):
    matches = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'make_world']
    if len(matches) != 1:
        raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите одну функцию make_world')
    return matches[0]


def _draft(function):
    first = function.body[0]
    if (not isinstance(first, ast.Assign) or not isinstance(first.value, ast.Call)
            or ast.unparse(first.value.func) not in ('WorldSketch', 'World.draft')):
        raise PlannerError('WORLD_SOURCE_INVALID', 'Начните make_world с объявления мира World')
    return first.value


def _world_name(call):
    return call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) else None


def _defaults(name):
    defaults = {'type': 'MissionProject', 'name': 'experiment', 'items': {}, 'world_fields': [],
                'model_headers': {}, 'world_metadata': {}}
    if name is not None:
        defaults['world_name'] = name
    return defaults


def _compact_inputs(inputs, name):
    defaults = _defaults(name)
    return world_headers({k: v for k, v in inputs.items() if k not in defaults or v != defaults[k]}, compact=True)


def _input_declaration(call):
    value = next((kw.value for kw in call.keywords if kw.arg == 'inputs'), None)
    if value is not None and not isinstance(value, ast.Dict):
        raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите словарь входных данных в World.draft')
    return value


def _additional(function):
    """The training data ends the world declaration and can reuse named literal copies."""
    body = function.body
    assignment = body[-2] if len(body) > 2 else None
    if not (isinstance(assignment, ast.Assign) and len(assignment.targets) == 1
            and ast.unparse(assignment.targets[0]) == 'world.additional'):
        return len(body) - 1, None, {}
    if not isinstance(assignment.value, ast.Dict):
        raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите дополнительные объекты мира словарём')
    start = len(body) - 2
    names = {}
    while start > 1:
        stmt = body[start - 1]
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
            break
        name = stmt.targets[0].id
        if name in names or name in ('world', 'deepcopy'):
            raise PlannerError('WORLD_SOURCE_INVALID', 'Задайте общие данные отдельными переменными')
        names[name] = _literal(stmt.value, {})
        start -= 1
    return start, assignment.value, names


def _literal(node, names=None):
    if names and 'world' in names and isinstance(node, ast.Call) and ast.unparse(node.func) == 'world.session':
        args = {k.arg:_literal(k.value) for k in node.keywords}
        if not node.args and len(args) == len(node.keywords) and None not in args:
            try:
                return names['world'].session(**args)
            except TypeError as error:
                raise PlannerError('WORLD_SESSION_CALL_INVALID', 'Проверьте имена аргументов world.session') from error
        raise PlannerError('WORLD_SESSION_CALL_INVALID', 'Укажите каждый аргумент world.session по имени один раз')
    if isinstance(node, ast.Dict):
        result, explicit = {}, set()
        for index, (key, child) in enumerate(zip(node.keys, node.values)):
            if key is None and index == 0 and names is not None and isinstance(child, ast.Call) and not child.keywords:
                if ast.unparse(child.func) == 'world.defaults' and len(child.args) == 1:
                    result = WorldSketch.defaults(_literal(child.args[0]))
                else:
                    result = _literal(child, names)
                if not isinstance(result, dict):
                    raise PlannerError('WORLD_SOURCE_INVALID', 'Для общих полей нужен словарь')
                continue
            if not isinstance(key, ast.Constant) or type(key.value) is not str or key.value in explicit:
                raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите разные строковые имена полей входных данных')
            result[key.value] = _literal(child, names)
            explicit.add(key.value)
        return result
    if isinstance(node, ast.List):
        return [_literal(child, names) for child in node.elts]
    if (names and isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'deepcopy'
            and not node.keywords and len(node.args) == 1 and isinstance(node.args[0], ast.Name)
            and node.args[0].id != 'world' and node.args[0].id in names):
        return deepcopy(names[node.args[0].id])
    if isinstance(node, ast.Constant) or isinstance(node, ast.UnaryOp) and isinstance(node.operand, ast.Constant):
        value = ast.literal_eval(node)
        if value is None or type(value) in (str, bool, int) or type(value) is float and math.isfinite(value):
            return value
    raise PlannerError('WORLD_SOURCE_INVALID', 'Во входах мира укажите значения Python или копии общих данных')


def _headers(function):
    call = _draft(function)
    declaration = _input_declaration(call)
    inputs = _defaults(_world_name(call))
    if declaration is not None:
        inputs.update(world_headers(_literal(declaration)))
    return inputs


def _uses_sessions(node):
    return node is not None and any(isinstance(n, ast.Call) and ast.unparse(n.func) == 'world.session'
                                    for n in ast.walk(node))


def world_inputs_from_source(text):
    """Read explicit inputs without importing the module or running user functions."""
    tree = ast.parse(text)
    function = _world_function(tree)
    _, additional, names = _additional(function)
    if _uses_sessions(additional):
        return _read_sketch(tree)[1]
    inputs = _headers(function)
    if additional is not None:
        inputs['project_inputs'] = _literal(additional, names)
    return inputs


def _python_value(value, indent, shared=None):
    """Format ordinary Python data without wrapping long strings or hiding numeric arrays."""
    if not isinstance(value, (dict, list)):
        if value is None or type(value) in (str, bool, int) or type(value) is float and math.isfinite(value):
            return repr(value)
        raise PlannerError('WORLD_SOURCE_INVALID', 'Проверьте тип и конечность значения входных данных')
    parts = []
    if shared and id(value) in shared:
        return _session_source(shared[id(value)], indent)
    if shared is not None:
        template = shared.get(repr(value))
        if template:
            name, common = template
            if common is None:
                return f'deepcopy({name})'
            parts.append(f'**deepcopy({name})')
            value = {k:v for k,v in value.items() if k not in common}
        elif isinstance(value, dict) and 'isactive' in value and 'type' in value:
            kind = value['type']
            try:
                defaults = WorldSketch.defaults(kind)
            except PlannerError:
                defaults = {}
            if defaults and defaults.keys() <= value.keys():
                parts.append(f'**world.defaults({kind!r})')
                value = {k:v for k,v in value.items() if k not in defaults or repr(v) != repr(defaults[k])}
                # Unpacking inserts metadata before name. Keep explicit overrides next to the named record.
                if 'name' in value and defaults.keys() & value.keys():
                    overrides = {k: value.pop(k) for k in defaults if k in value}
                    fields = {}
                    for key, item in value.items():
                        fields[key] = item
                        if key == 'name':
                            fields.update(overrides)
                    value = fields
    if isinstance(value, dict):
        left, right = '{', '}'
        parts.extend(f'{key!r}: {_python_value(child, indent + 4, shared)}' for key, child in value.items())
    else:
        left, right = '[', ']'
        parts = [_python_value(child, indent + 4, shared) for child in value]
    flat = left + ', '.join(parts) + right
    if not parts or '\n' not in flat and len(flat) + indent <= 112:
        return flat
    if isinstance(value, list) and all(type(item) in (float, int, bool) or item is None for item in value):
        rows = []
        for part in parts:
            if rows and len(rows[-1]) + len(part) + indent + 6 < 112:
                rows[-1] += ', ' + part
            else:
                rows.append(part)
        parts = rows
    return left + '\n' + ''.join(' ' * (indent + 4) + part + ',\n' for part in parts) + ' ' * indent + right


def _additional_source(data, sketch):
    """Factor shared settings and exact copies without coupling individual training records."""
    import keyword

    def groups(item, field='record'):
        children = item.items() if isinstance(item, dict) else enumerate(item)
        for key, child in children:
            if isinstance(child, (dict, list)):
                if args := _session_args(child, sketch):
                    shared[id(child)] = args
                    continue
                label = key if isinstance(key, str) else field
                yield label, child
                yield from groups(child, label)

    declarations, shared = {}, {}

    def declare(label, value):
        key = re.sub(r'\W+', '_', label)
        if not key.isidentifier() or keyword.iskeyword(key):
            key = 'record'
        name = key
        index = 1
        while name in ('deepcopy', 'world', 'World', 'u', 'float', '__file__') or name in declarations:
            index += 1
            name = f'{key}_{index}'
        declarations[name] = value
        return name

    rows = list(groups(data))
    shapes = {}
    for key, item in rows:
        if isinstance(item, dict) and len(item) >= 4:
            kind = item.get('type')
            label = re.sub(r'(?<!^)(?=[A-Z])', '_', kind).lower() if isinstance(kind, str) else key
            shapes.setdefault((label, frozenset(item)), []).append(item)
    def share(label, records):
        if len(records) < 3:
            return
        first = records[0]
        common = {k:v for k,v in first.items() if all(repr(row[k]) == repr(v) for row in records[1:])}
        if 3 <= len(common) < len(first):
            name = declare('common_' + label, common)
            for record in records:
                shared[repr(record)] = name, common

    for (label, keys), records in shapes.items():
        # A recurring physical object may keep its own coordinates and drive settings across sessions.
        singular = label.removesuffix('s')
        identity = singular + '_id'
        groups_by_id = {}
        if identity in keys:
            for row in records:
                if isinstance(row[identity], str):
                    groups_by_id.setdefault(row[identity], []).append(row)
        if groups_by_id and all(len(group) >= 3 for group in groups_by_id.values()):
            for name, group in groups_by_id.items():
                share(singular + '_' + name, group)
        else:
            share(label, records)
    counts = Counter(repr(value) for _, value in rows)
    for key, value in rows:
        signature = repr(value)
        if isinstance(value, dict) and len(value) == 1:
            continue
        if len(signature) >= 240 and counts[signature] >= 2 and signature not in shared:
            shared[signature] = declare(key, value), None
    body = _python_value(data, 4, shared)
    lines = [f'    {name} = {_python_value(value, 4, {})}' for name, value in declarations.items()
             if f'deepcopy({name})' in body]
    lines.append('    world.additional = ' + body)
    return '\n'.join(lines) + '\n'


def _notes(text):
    from io import StringIO
    from tokenize import COMMENT, generate_tokens
    return [t.string for t in generate_tokens(StringIO(text).readline) if t.type == COMMENT]


def _update_literals(text, node, value, names):
    """Change only the touched leaves, preserving comments and Python numeric types."""
    raw = text.encode()
    offsets = [0]
    for line in raw.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    edits = []

    def matches(left, right):
        # Unpacking may move common fields. Preserve exact numeric types, including 1 vs 1.0.
        return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)

    def update_keys(part, desired, indent):
        """Add and remove whole lines in a generated dictionary without rewriting unrelated data."""
        present = {key.value for key in part.keys if key is not None}
        if part.keys and part.keys[0] is None:
            base = _literal(ast.Dict(keys=[None], values=[part.values[0]]), names)
            if not base.keys() <= desired.keys():
                return False
            desired = {key: item for key, item in desired.items()
                       if key in present or key not in base or not matches(item, base[key])}
            if present < desired.keys():
                last = part.values[-1]
                end = offsets[last.end_lineno - 1] + last.end_col_offset
                extra = ''.join(f', {key!r}: {_python_value(item, indent + 4)}'
                                for key, item in desired.items() if key not in present)
                edits.append((end, end, extra.encode()))
                return True
        if present == desired.keys():
            return True
        if not part.keys or not desired or part.lineno == part.end_lineno:
            return False
        closing = offsets[part.end_lineno - 1]
        if raw[closing:closing + part.end_col_offset - 1].strip():
            return False
        pending = []
        for key, child in zip(part.keys, part.values):
            if key is None:
                continue
            begin = offsets[key.lineno - 1]
            end = offsets[child.end_lineno]
            if raw[begin:begin + key.col_offset].strip() or raw[offsets[child.end_lineno - 1] + child.end_col_offset:end].strip() != b',':
                return False
            if key.value not in desired:
                if b'#' in raw[begin:end]:
                    return False
                pending.append((begin, end, b''))
        for key, item in desired.items():
            if key not in present:
                line = ' ' * (indent + 4) + f'{key!r}: {_python_value(item, indent + 4)},\n'
                pending.append((closing, closing, line.encode()))
        edits.extend(pending)
        return True

    def visit(part, desired, indent):
        if isinstance(part, ast.Dict) and isinstance(desired, dict) and update_keys(part, desired, indent):
            for key, child in zip(part.keys, part.values):
                if key is not None and key.value in desired:
                    visit(child, desired[key.value], indent + 4)
            return
        if isinstance(part, ast.List) and isinstance(desired, list) and len(part.elts) == len(desired):
            for child, item in zip(part.elts, desired):
                visit(child, item, indent + 4)
            return
        session = isinstance(part, ast.Call) and ast.unparse(part.func) == 'world.session'
        if session:
            args = _session_args(desired, names.get('world'))
            if args and args.keys() == {kw.arg for kw in part.keywords}:
                for kw in part.keywords:
                    visit(kw.value, args[kw.arg], indent + 4)
                return
        start = offsets[part.lineno - 1] + part.col_offset
        end = offsets[part.end_lineno - 1] + part.end_col_offset
        if session or isinstance(part, (ast.List, ast.Dict)):
            notes = _notes(raw[start:end].decode())
        else:
            if matches(_literal(part, names), desired):
                return
            notes = []
        shared = {repr(v): (k, None) for k, v in names.items()} if names is not None else None
        rendered = _session_source(args, indent) if session and args else _python_value(desired, indent, shared)
        if notes:
            rendered = '(\n' + ''.join(' ' * indent + s + '\n' for s in notes) + ' ' * indent + rendered + ')'
        edits.append((start, end, rendered.encode()))

    visit(node, value, 4)
    for start, end, replacement in reversed(sorted(edits, key=lambda row: row[0])):
        raw = raw[:start] + replacement + raw[end:]
    return raw.decode()


def _append_keyword(text, call, keyword):
    last = (call.keywords or call.args or [call.func])[-1]
    end = len(''.join(text.splitlines(keepends=True)[:last.end_lineno - 1]).encode()) + last.end_col_offset
    if last is call.func:
        end = text.encode().index(b'(', end) + 1
    arg = ('' if last is call.func else ', ') + keyword
    return (text.encode()[:end] + arg.encode() + text.encode()[end:]).decode()


def _bind_template(text, function, call):
    uses_template = any(isinstance(n, ast.Call) and ast.unparse(n.func) == 'world.use' for n in ast.walk(function))
    if not uses_template or any(kw.arg == 'source' for kw in call.keywords):
        return text
    return _append_keyword(text, call, 'source=__file__')


def shared_telescope(files, worlds, *, previous=None):
    """Keep the shared instrument relative to the copied world module."""
    result = world_templates.shared_telescope(files, worlds, previous=previous)
    if result:
        for stem in worlds.values():
            path = stem + '.py'
            function = _world_function(ast.parse(result[path]))
            result[path] = _bind_template(result[path], function, _draft(function))
    return result


def _session_source(args, indent):
    fields = [f'{key}={_python_value(value, indent + 4)}' for key, value in args.items()]
    return 'world.session(\n' + ''.join(' '*(indent+4) + f + ',\n' for f in fields) + ' '*indent + ')'


def _session_args(value, sketch):
    """Factor an intent only if every field including provenance survives the round trip."""
    if sketch is None or not isinstance(value, dict) or value.get('type') != 'ExperimentIntent':
        return
    for model in sketch.project.get_all():
        try:
            scene = value['snapshot']
            goals = list(value['goals']['items'].values())
            args = dict(model=model, horizon_s=scene['horizon_s'], exposure_s=goals[0]['duration_s'],
                        settle_s=scene['config']['stations'][0]['settle_s'], seed=value['seed'],
                        targets=[g['target_id'] for g in goals])
            if value['name'] != model:
                args['name'] = value['name']
            if json_bytes(sketch.session(**args)) == json_bytes(value):
                return dict(args, basis=sketch._session_basis(model)[2])
        except (KeyError, IndexError, AttributeError, TypeError, PlannerError):
            continue


def with_world_inputs(text, inputs):
    """Update the literal data in make_world without reformatting the physical program."""
    function = _world_function(ast.parse(text))
    call = _draft(function)
    declaration = _input_declaration(call)
    data = _compact_inputs(inputs, _world_name(call))
    records = data.pop('project_inputs', None)
    if declaration is not None:
        text = _update_literals(text, declaration, data, None)
    elif data:
        text = _append_keyword(text, call, 'inputs=' + _python_value(data, 4))
    tree = ast.parse(text)
    function = _world_function(tree)
    start, additional, names = _additional(function)
    sketch = None
    if records and (additional is None or _uses_sessions(additional)):
        if not any(isinstance(n, ast.Call) and ast.unparse(n.func) == 'world.use' for n in ast.walk(function)):
            model = deepcopy(tree)
            del _world_function(model).body[start:-1]
            sketch = _read_sketch(model)[0]
            names['world'] = sketch
    if additional is not None and records is not None:
        text = _update_literals(text, additional, records, names)
    elif additional is not None or records is not None:
        lines = text.splitlines(keepends=True)
        section = slice(function.body[start].lineno - 1, function.body[-1].lineno - 1)
        lines[section] = [_additional_source(records, sketch)] if records is not None else [
            '    ' + note + '\n' for note in _notes(''.join(lines[section]))]
        text = ''.join(lines)
    if 'deepcopy(' in text and 'from copy import deepcopy' not in text:
        text = text.replace('def make_world(', 'from copy import deepcopy\n\ndef make_world(', 1)
    return text


def _read_sketch(tree, name=None, templates=None, registered_files=None):
    function = _world_function(tree)
    inputs = _headers(function)
    start, additional, local = _additional(function)
    del function.body[start:-1]
    if registered_files:
        inputs['registered_files'] = registered_files
    tree = world_templates.expanded(tree, templates or {})
    explicit = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and isinstance(n.func.value, ast.Name) and n.func.value.id == 'world'
                   and n.func.attr == 'model' for n in ast.walk(tree))
    sketch = WorldSketch(name, inputs=inputs)
    function, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'make_world']
    first, *statements, last = function.body
    if not (isinstance(first, ast.Assign) and [ast.unparse(x) for x in first.targets] == ['world']
            and isinstance(first.value, ast.Call) and ast.unparse(first.value.func) in ('WorldSketch','World.draft')
            and isinstance(last, ast.Return) and ast.unparse(last.value) == 'world'):
        raise PlannerError('WORLD_SOURCE_INVALID', 'Ожидается функция make_world с объявлением мира World')
    if first.value.args:
        name, = first.value.args
        sketch.name = ast.literal_eval(name)
        if not isinstance(sketch.name, str):
            raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите название мира')
    from planner.plugins.experiment.world.modules import selection
    names, targets = {}, {}
    for stmt in statements:
        if selection(tree, stmt, sketch.project, targets, names):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute) and not call.args:
                obj = call.func.value
                if isinstance(obj, ast.Name) and obj.id == 'world' and call.func.attr in (
                        *_ROWS, 'settings', 'model', 'goal', 'goal_series', 'observe_goals', 'place', 'observe_series', 'transfer_series'):
                    method = getattr(sketch, call.func.attr)
                elif (call.func.attr == 'configure' and isinstance(obj, ast.Call) and
                      ast.unparse(obj.func) == 'world.receiver' and len(obj.args) == 1 and not obj.keywords):
                    method = sketch.receiver(_value(obj.args[0], sketch, names)).configure
                else:
                    raise PlannerError('WORLD_SOURCE_INVALID', 'Выберите действие мира или приёмника')
                fields = {}
                for key in call.keywords:
                    if key.arg is None:
                        fields.update(_value(key.value, sketch, names))
                    else:
                        fields[key.arg] = _value(key.value, sketch, names)
                method(**fields)
                continue
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
            if isinstance(target,ast.Name) and target.id not in ('world','u','Path','WorldSketch') and target.id not in names and target.id not in targets:
                names[target.id] = _value(stmt.value, sketch, names)
                continue
            if isinstance(target, ast.Attribute) and target.attr == 'sefd' and isinstance(target.value, ast.Call) and ast.unparse(target.value.func) == 'world.receiver' and not target.value.keywords:
                name, = target.value.args
                sketch.receiver(_value(name, sketch)).sefd = _value(stmt.value, sketch, names)
                continue
        raise PlannerError('WORLD_SOURCE_INVALID', 'Для вычисляемого Python используйте подготовку входов в IDE')
    if additional is not None:
        local['world'] = sketch
        sketch.additional = inputs['project_inputs'] = _literal(additional, local)
    return sketch, inputs, explicit


def read_world_source(text, entity, models, *, partial=False, templates=None, registered_files=None, include_inputs=False):
    """Read declarations inside make_world without importing or calling a user's functions."""
    sketch, inputs, explicit = _read_sketch(ast.parse(text), entity['name'], templates, registered_files)
    for name in _ROWS.values():
        rows = sketch.definition.get(name, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise PlannerError('WORLD_SOURCE_INVALID', f'Поле {name} должно содержать список объектов')
    components = sketch.definition['components']
    if any(not isinstance(row.get('id'), str) or not isinstance(row.get('roles', []), list) for row in components):
        raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите имя и роли каждого объекта мира')
    if len({row['id'] for row in components}) != len(components):
        raise PlannerError('WORLD_OBJECT_DUPLICATE', 'Названия объектов мира должны различаться')
    native = {item.name:item.to_dict() for item in sketch.project.get_all().values()}
    if explicit and not partial:
        bound = {entry['input_ref'] for entry in sketch.definition.get('model_bindings',[])}
        if native.keys()!=bound:
            raise PlannerError('WORLD_SOURCE_INVALID','Свяжите каждую объявленную модель с объектом мира')
    changed = {name:value for name,value in native.items() if models.get(name)!=value}
    world = sketch.build().to_dict() if not partial and (explicit or inputs['world_metadata']) else {**entity,'name':sketch.name,'data':sketch.definition}
    result = {'world': world, 'models': changed}
    if include_inputs:
        result['physical_inputs'] = inputs
    return result


def refresh_world_source(previous, generated):
    """Replace the board's declaration and keep the author's comments and other functions."""
    old = _world_function(ast.parse(previous))
    new = _world_function(ast.parse(generated))
    before = previous.splitlines(keepends=True)
    after = generated.splitlines(keepends=True)
    notes = _notes(''.join(before[old.lineno - 1:old.end_lineno]))
    replacement = after[new.lineno - 1:new.end_lineno - 1]
    replacement.extend('    ' + note + '\n' for note in notes)
    replacement.append(after[new.end_lineno - 1])
    before[old.lineno - 1:old.end_lineno] = replacement
    result = ''.join(before)
    if 'World.draft(' in generated and 'from planner import World' not in result:
        result = result.replace('from planner.world_source import WorldSketch','from planner.world_source import WorldSketch\nfrom planner import World',1)
    marker = 'from planner import World' if 'from planner import World' in result else 'from planner.world_source import WorldSketch'
    if 'from copy import deepcopy' in generated and 'from copy import deepcopy' not in result:
        result = result.replace(marker, 'from copy import deepcopy\n' + marker, 1)
    if 'from astropy import units as u' in generated and 'from astropy import units as u' not in result:
        result = result.replace(marker, 'from astropy import units as u\n' + marker, 1)
    return result
