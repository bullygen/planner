"""Editable Python for a physical world, including a sketch with unfinished fields."""
import ast
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from planner.errors import PlannerError
from planner.domain import MissionProject
from planner.authoring import WorldSketch
from planner.plugins.experiment.experiment_system import rename_references, system_product
from planner.plugins.experiment.world import measurements, program, templates as world_templates
from planner.plugins.experiment.world.files import file_roles, select_file, selected_files
from planner.plugins.experiment.world.measurements import apply_screen_dimensions
from planner.plugins.experiment.world.program import edited_models, goal_model, observations
from planner.plugins.experiment.world.templates import shared_telescope

__all__ = [
    "apply_screen_dimensions", "edited_models", "file_roles", "goal_model", "load_world_project", "observations",
    "project_worlds", "read_world_source", "refresh_world_source", "rename_references", "render_world", "run_world_program",
    "select_file", "selected_files", "shared_telescope",
]


_ROWS = {'component': 'components', 'mount': 'mounts', 'connect': 'connections', 'bind': 'model_bindings',
         'observe': 'observations', 'transfer': 'transfers', 'condition': 'state_conditions', 'constraint': 'constraints'}
_TECHNICAL = re.compile(r'(?:^parameter_registry_binding$|^confirmation_ref$|^retrieval_date$|sha256|digest|fingerprint|passport|(?:^|_)(?:hash|version|revision|commit)s?(?:_|$))', re.I)
_OPAQUE = re.compile(r'(?:\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b|(?<![a-z0-9.])[\da-f]{16,64}(?![a-z0-9.])|[_-][\da-f]{8,}(?:\b|_))', re.I)


def load_world_project(entry, *modules, versions=None, base=None):
    """Build the observing project from its editable physical world modules."""
    from runpy import run_path
    from planner.client.project_inputs import apply_input_versions
    items = (base if base is not None else MissionProject(name='experiment')).to_dict()
    for filename in modules:
        sketch = run_path(str(Path(entry).with_name(filename)))['make_world']()
        items['items'].update(sketch.additional)
        for model in sketch.project.get_all().values():
            items['items'][model.name] = model.to_dict()
        world = sketch.build().to_dict()
        items['items'][world['name']] = world
    return apply_input_versions(MissionProject.from_dict(items), versions or {})


def run_world_program(main, make_project, entry):
    """Run the program or prepare the same editable input files for adoption by a workspace."""
    from planner.client.project_inputs import preparation_context, write_prepared_inputs
    context = preparation_context()
    if context is None:
        return main()
    if len(context['argv']) > 1:
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Измените настройки в физических файлах проекта')
    manifest = json.loads(Path(entry).with_name('aps-project.json').read_text(encoding='utf-8'))
    bindings = {alias:row['entity'] for alias,row in manifest['sections']['program']['inputs'].items()}
    return write_prepared_inputs(make_project(), context, bindings)


def project_worlds(entry, *modules):
    """Connect world files to an existing project builder, preserving its user code and call signature."""
    from functools import wraps
    from planner.client.project_inputs import preparation_context
    def decorate(make_project):
        @wraps(make_project)
        def load(*args, **kwargs):
            project = make_project(*args, **kwargs)
            return project if preparation_context() is not None else load_world_project(entry,*modules,base=project)
        return load
    return decorate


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
        self.named_files = input_files is not None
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


def _model_fields(item, *, legacy=False):
    """Keep editable measurements in Python and bind their supporting records to the named model."""
    fields = deepcopy(item)
    groups = fields.pop('goals', {})
    goals = groups.pop('items', {})
    if fields.get('type') != 'ExperimentIntent':
        _entity_defaults(fields)
        fields['goals'] = {**groups, 'items':{}}
        return fields, goals, {}
    scenario = fields.pop('scenario')
    profile = scenario.pop('profile')
    headers = {}

    def metadata(role, row, keys):
        _entity_defaults(row)
        row.pop('type',None)
        moved = {k:row.pop(k) for k in keys if k in row}
        if moved:
            headers[role] = moved

    metadata('model',fields,('provenance','payload_refs'))
    metadata('scenario',scenario,('name','provenance','payload_refs','isactive','goal_reference_fields'))
    metadata('profile',profile,('name','provenance','payload_refs','isactive'))
    metadata('collection',groups,('name','isactive'))
    if profile.get('config')=={}:
        del profile['config']
    kind = scenario.pop('scenario')
    configuration = scenario.pop('config')
    if not legacy:
        records = {name: row.pop(key) for name, row, key in measurements.configuration_records(configuration) if key in row}
        if records:
            headers['configuration'] = records
    original_screen=headers.get('model',{}).get('provenance',{}).get('screen')
    screen=measurements.screen(original_screen, configuration, authored=False)
    if screen:
        fields['sunshade']=screen
        for key in screen:
            original_screen.pop(key)
    seed = scenario.pop('seed')
    if fields.get('seed',42)!=seed:
        fields['scenario_seed'] = seed
    for key, goal in goals.items():
        _entity_defaults(goal)
        if goal.get('type')=='ObservationGoal':
            del goal['type']
        notes = {name:goal.pop(name) for name in ('provenance','payload_refs') if name in goal}
        if notes:
            headers.setdefault('goals',{})[key] = notes
    return {'name':fields.pop('name'), 'kind':kind, **scenario, 'engines':profile,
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
        file_refs = key == 'file_refs' and shared and shared.named_files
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
                expr = f'({item!r} * u.Jy).to_value(u.Jy)'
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


def render_world(entity, models, *, explicit_models=False, input_file="physical_inputs.json", partial=False, input_files=None, _legacy_fields=False):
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
        declared = {name:_model_fields(model, legacy=_legacy_fields) for name,model in models.items()}
        configs = {name: fields.get('config') for name, (fields, _, _) in declared.items()}
    else:
        configs = {name: model.get('scenario', {}).get('config') for name, model in models.items()}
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
        shared = _SharedFields(calls, None if _legacy_fields else (input_files or {}))
        for shared.owner, method, fields in calls:
            body.append(_call(method, fields, stored, shared))
        shared.owner = entity['name']
    placements = _placements(data,models) if explicit_models else None
    if placements:
        body.extend(_call('place', fields, stored) for fields in placements)
    # WorldSketch initializes collections in a different order than saved projects.
    # Order sections only, retaining the user-defined order of observations and actions.
    canonical = explicit_models and not _legacy_fields
    for key, value in (sorted(data.items()) if canonical else data.items()):
        if key == 'schema_version' or key in clock or placements and key in ('components','mounts','model_bindings'):
            continue
        if key in rows and isinstance(value, list) and all(isinstance(row, dict) for row in value):
            if canonical and key in ('observations', 'transfers'):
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
    # A project module also loads shared inputs, even before its first model is bound.
    needed = bool(explicit_models or models or stored or not args)
    if needed:
        args.append(f'inputs=Path(__file__).with_name({json.dumps(input_file)})')
    lines = (['from pathlib import Path'] if needed else []) + ['from astropy import units as u',
        'from planner import World', '', '', 'def make_world():',
        '    world = World.draft(' + ', '.join(args) + ')', *first, *(shared.lines if shared else []), *body, '    return world', '', '',
        'if __name__ == "__main__":', '    world = make_world()', '']
    if any('deepcopy(' in line for line in lines):
        lines.insert(0, 'from copy import deepcopy')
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
    return {'source_text':'\n'.join(lines), 'physical_inputs':physical_inputs, 'needs_inputs':needed}


def _value(node, sketch, names=None):
    from astropy import units as u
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


def read_world_source(text, entity, models, *, physical_inputs=None, partial=False, templates=None, registered_files=None):
    """Read declarations inside make_world without importing or calling a user's functions."""
    tree = world_templates.expanded(ast.parse(text), templates or {})
    explicit = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and isinstance(n.func.value, ast.Name) and n.func.value.id == 'world'
                   and n.func.attr == 'model' for n in ast.walk(tree))
    inputs = physical_inputs
    if inputs is None:
        inputs = render_world(entity, models, explicit_models=explicit)['physical_inputs']
        indices = [n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and
                   ast.unparse(n.func) == 'world.saved' and len(n.args) == 1 and isinstance(n.args[0], ast.Constant)
                   and type(n.args[0].value) is int]
        if indices and max(indices) >= len(inputs['world_fields']):
            previous = render_world(entity, models, explicit_models=explicit, _legacy_fields=True)['physical_inputs']
            inputs['world_fields'] = previous['world_fields']
            if 'model_headers' in previous:
                inputs['model_headers'] = previous['model_headers']
        if registered_files:
            inputs['registered_files'] = registered_files
    sketch = WorldSketch(entity['name'], inputs=inputs)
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
    names = {}
    for stmt in statements:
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
            if isinstance(target,ast.Name) and target.id not in ('world','u','Path','WorldSketch') and target.id not in names:
                names[target.id] = _value(stmt.value, sketch, names)
                continue
            if isinstance(target, ast.Attribute) and target.attr == 'sefd' and isinstance(target.value, ast.Call) and ast.unparse(target.value.func) == 'world.receiver' and not target.value.keywords:
                name, = target.value.args
                sketch.receiver(_value(name, sketch)).sefd = _value(stmt.value, sketch, names)
                continue
        raise PlannerError('WORLD_SOURCE_INVALID', 'Для вычисляемого Python используйте подготовку входов в IDE')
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
    if explicit and physical_inputs is not None and not partial:
        bound = {entry['input_ref'] for entry in sketch.definition.get('model_bindings',[])}
        if native.keys()!=bound:
            raise PlannerError('WORLD_SOURCE_INVALID','Свяжите каждую объявленную модель с объектом мира')
    changed = {name:value for name,value in native.items() if models.get(name)!=value}
    world = sketch.build().to_dict() if not partial and physical_inputs and 'world_metadata' in physical_inputs else {**entity,'name':sketch.name,'data':sketch.definition}
    return {'world':world, 'models':changed}


def refresh_world_source(previous, generated):
    """Replace the board's declaration and keep the author's comments and other functions."""
    from io import StringIO
    from tokenize import COMMENT, generate_tokens

    def declaration(source):
        matches = [node for node in ast.parse(source).body
                   if isinstance(node, ast.FunctionDef) and node.name == 'make_world']
        if len(matches) != 1:
            raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите одну функцию make_world')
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
    if 'World.draft(' in generated and 'from planner import World' not in result:
        result = result.replace('from planner.world_source import WorldSketch','from planner.world_source import WorldSketch\nfrom planner import World',1)
    marker = 'from planner import World' if 'from planner import World' in result else 'from planner.world_source import WorldSketch'
    for required in ('from pathlib import Path', 'from copy import deepcopy'):
        if required in generated and required not in result:
            result = result.replace(marker, required + '\n' + marker, 1)
    return result
