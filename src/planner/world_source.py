"""Editable Python for a physical world, including a sketch with unfinished fields."""
import ast
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path
import re

from planner.errors import PlannerError
from planner.domain import ExperimentIntent, MissionProject
from planner import world_program, world_measurements, world_templates
from planner.authoring import MountedReceiver, World
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, system_product


_ROWS = {'component': 'components', 'mount': 'mounts', 'connect': 'connections', 'bind': 'model_bindings',
         'observe': 'observations', 'transfer': 'transfers', 'condition': 'state_conditions', 'constraint': 'constraints'}
_BASE = ('components', 'mounts', 'connections', 'observations', 'transfers')
_TECHNICAL = re.compile(r'(?:^parameter_registry_binding$|^confirmation_ref$|^retrieval_date$|sha256|digest|fingerprint|passport|(?:^|_)(?:hash|version|revision|commit)s?(?:_|$))', re.I)
_OPAQUE = re.compile(r'(?:\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b|(?<![a-z0-9.])[\da-f]{16,64}(?![a-z0-9.])|[_-][\da-f]{8,}(?:\b|_))', re.I)


class WorldSketch:
    """Place objects and tasks first. Call build() when the physical fields are complete."""

    def __init__(self, name=None, *, inputs=None):
        self._directory = Path(inputs).parent if isinstance(inputs, (str, Path)) else None
        if isinstance(inputs, (str, Path)):
            inputs = json.loads(Path(inputs).read_text(encoding='utf-8'))
        inputs = inputs or {}
        self.name = name if name is not None else inputs.get('world_name', '')
        self._native = {}
        self._project = MissionProject.from_dict({'type':'MissionProject', 'name':'experiment', 'items':deepcopy(inputs.get('items', {}))})
        self._saved = inputs.get('world_fields', [])
        self.additional = inputs.get('project_inputs', {})
        self._world_metadata = inputs.get('world_metadata', {})
        self._model_headers = inputs.get('model_headers', {})
        self._calibrations = inputs.get('calibrations', {})
        self._precedence = inputs.get('precedence', {})
        self.definition = {'schema_version': SYSTEM_FORMAT, **{key: [] for key in _BASE}}

    def use(self, name, **parameters):
        """Configure this world with a shared instrument file and its physical parameter values."""
        world_templates.use(self,self._directory,name,parameters)

    def model(self, **fields):
        """Declare a native model before adding its observing goals."""
        fields = deepcopy(fields)
        name = fields['name']
        if 'kind' in fields and 'type' not in fields:
            header = self._model_headers.get(name, {})
            profile = {'type':'EngineProfile', 'name':name, **header.get('profile', {}), **fields.pop('engines')}
            groups = {'type':'Goals', 'name':'goals', **header.get('collection', {}), 'items':{}}
            snapshot = {'type':'ScenarioSnapshot', 'name':name, **header.get('scenario',{}),
                        'scenario':fields.pop('kind'), 'profile':profile}
            for key in ('epoch_utc','frame','time_scale','horizon_s','time_quantum_s','sandbox','config'):
                snapshot[key] = fields.pop(key) if key in fields else self.definition[key]
            snapshot['seed'] = fields.pop('scenario_seed', fields.get('seed', 42))
            fields = {'type':'ExperimentIntent', **header.get('model',{}), **fields, 'scenario':snapshot, 'goals':groups}
            if 'sunshade' in fields:
                screen=_screen(fields.pop('sunshade'),snapshot['config'],authored=True)
                if screen is None:
                    raise PlannerError('WORLD_SOURCE_INVALID','Укажите размеры секций экрана и правую грань')
                origin=deepcopy(fields.get('provenance',{}))
                origin['screen']={**origin.get('screen',{}),**screen}
                fields['provenance']=origin
        self._native[name] = fields

    def _model_name(self, name):
        if name is not None:
            return name
        names = set(self._native) | {item.name for item in self._project.get_items()
                                     if isinstance(item,ExperimentIntent)}
        if len(names)!=1:
            raise PlannerError('WORLD_SOURCE_INVALID','Выберите модель по имени')
        return next(iter(names))

    def goal(self, *, model_name=None, goal_key=None, exposure=None, **fields):
        """Place one observing goal in the declared physical model."""
        model_name = self._model_name(model_name)
        if model_name not in self._native:
            native=self._project.get_item(model_name)
            if native is None:
                raise PlannerError('WORLD_SOURCE_INVALID','Сначала объявите модель для цели')
            self._native[model_name]=native.to_dict()
        if exposure is not None:
            fields['duration_s'] = World.exposure_seconds(exposure)
        key = goal_key if goal_key is not None else fields['name']
        header = self._model_headers.get(model_name,{}).get('goals',{}).get(key,{})
        self._native[model_name]['goals']['items'][key] = {'type':'ObservationGoal', **header, **fields}

    def goal_series(self, *, model_name=None, goals, **settings):
        """Set up a series of scans with common instrument settings and individual overrides."""
        for row in goals:
            fields = {**settings, **row}
            if 'parameters' in settings:
                fields['parameters'] = {**settings['parameters'], **row.get('parameters',{})}
            if 'duration_s' in row:
                fields.pop('exposure',None)
            self.goal(model_name=model_name, **fields)

    def observe_goals(self, *, model_name=None, goals, **fields):
        """Observe the targets for their declared exposure with the selected instruments."""
        model_name = self._model_name(model_name)
        native = self._native.get(model_name)
        if native is None:
            native = self.project.get_item(model_name).to_dict()
        for identity in goals:
            goal = native['goals']['items'][identity]
            self.observe(id=identity, target_id=goal['target_id'], duration_s=goal['duration_s'], **fields)

    def calibration(self, *, name, values, **fields):
        """Use physical quantities and limits with the source record of each instrument parameter."""
        return world_measurements.calibration(self._calibrations,name,values,**fields)

    def precedence(self, *, before, after, minimum_gap=None, maximum_gap=None, **fields):
        """Require one action to precede another and optionally set the interval between them."""
        reference = self._precedence.get(before,{}).get(after,{'name':'before-'+after,'kind':'hard','approval_state':'draft'})
        row = {**reference, **fields}
        expression = {'kind':'precedence','before':before,'after':after}
        if minimum_gap is not None:
            expression['min_gap_s'] = World.exposure_seconds(minimum_gap)
        if maximum_gap is not None:
            expression['max_gap_s'] = World.exposure_seconds(maximum_gap)
        return {**row,'expression':expression}

    def sequence(self, **fields):
        sequence = world_program.sequence(**fields)
        for index,row in enumerate(sequence):
            edge = row['expression']
            header = self._precedence.get(edge['before'],{}).get(edge['after'])
            if header is not None:
                sequence[index] = {**header,'expression':edge}
        return sequence

    @property
    def project(self):
        if self._native:
            items = self._project.to_dict()
            items['items'].update(self._native)
            self._project = MissionProject.from_dict(items)
            self._native.clear()
        return self._project

    @staticmethod
    def frequency_edges(*, first, spacing, count):
        """Uniform channel edges. The native spectral input stores frequencies in Hz."""
        from astropy import units as u
        if type(count) is not int or not 1 <= count <= 16384:
            raise PlannerError('SPECTRUM_INPUT', 'Укажите количество границ спектральных каналов')
        begin, step = float(first.to_value(u.Hz)), float(spacing.to_value(u.Hz))
        return [begin + index * step for index in range(count)]

    @staticmethod
    def channel_response(*, channels, weights, overrides=None):
        """Slide the stated spectral weights over adjacent input channels.

        An override maps an output/input channel pair, counted from zero, to a different gain.
        """
        if (type(channels) is not int or not isinstance(weights, list) or not weights
                or len(weights) > channels or channels * (channels - len(weights) + 1) > 65536):
            raise PlannerError('SPECTRUM_INPUT', 'Укажите число каналов и коэффициенты спектрального отклика')
        result = [[0.0] * channels for _ in range(channels - len(weights) + 1)]
        for index, row in enumerate(result):
            row[index:index+len(weights)] = weights
        for (out_index, in_index), coefficient in (overrides or {}).items():
            if not (0 <= out_index < len(result) and 0 <= in_index < channels):
                raise PlannerError('SPECTRUM_INPUT', 'Выберите существующие входной и выходной каналы')
            result[out_index][in_index] = coefficient
        return result

    def saved(self, index):
        """Read a field stored with the original input models."""
        return deepcopy(self._saved[index])

    def settings(self, **fields):
        self.definition.update(fields)

    def component(self, **fields):
        self.definition['components'].append(fields)

    def place(self, *, model_name=None, station=None, source=None, instrument=None, on=None, name=None, title=None):
        """Place one native component using the same station, target and mount operations as World."""
        if not hasattr(self,'_design'):
            self._design = World(self.name, title=self.definition.get('system_id',self.name), model=None)
            self._placed = {}
        model_name = self._model_name(model_name)
        native = self.project.get_item(model_name)
        if native is None or sum(v is not None for v in (station,source,instrument))>1:
            raise PlannerError('WORLD_SOURCE_INVALID', 'Выберите один объект существующей модели')
        design = self._design
        options = {k:v for k,v in (('name',name),('title',title)) if v is not None}
        if instrument is not None:
            carrier = self._placed[on]
            if carrier.model.name!=model_name:
                raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Выберите прибор модели носителя')
            component = design.mount(instrument, on=carrier, **options)
            self.mount(**design._mounts[-1])
        elif source is not None:
            component = design.source(source, model=native, **options)
        elif station is not None:
            component = design.station(station, model=native, **options)
        else:
            component = design.spacecraft(model=native, **options)
        self._placed[component.name] = component
        self.component(**design._components[component.name])
        self.bind(**design._bindings[-1])

    def bind(self, **fields):
        """Bind one component or a mapping of component names to objects in the same model."""
        bindings = self.definition.setdefault('model_bindings', [])
        if fields.keys() == {'input_ref', 'objects'} and isinstance(fields['objects'], dict):
            bindings.extend({'component_id': component, 'input_ref': fields['input_ref'], 'object_id': native}
                            for component, native in fields['objects'].items())
        else:
            bindings.append(fields)

    def mount(self, **fields):
        self.definition['mounts'].append(fields)

    def connect(self, **fields):
        self.definition['connections'].append(fields)

    def observe(self, *, exposure=None, **fields):
        if exposure is not None:
            fields['duration_s'] = World.exposure_seconds(exposure)
        self.definition['observations'].append(fields)

    def observe_series(self, *, requests, exposure=None, **settings):
        """Use the declared targets and instruments for each request in a scan series."""
        for request in requests:
            row = {**settings, **request}
            self.observe(exposure=None if 'duration_s' in row else exposure, **row)

    def transfer_series(self, *, requests, **settings):
        """Send a sequence of measurement products with shared transfer settings."""
        for request in requests:
            self.transfer(**{**settings, **request})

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
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', f'Требуется исходная модель для прибора «{name}»')
        return MountedReceiver(name, native, model, self, 'instrument')

    def build(self):
        product = World.compose(self.name, **{k:v for k,v in self.definition.items() if k!='schema_version'})
        if self._world_metadata:
            from planner.domain import DataProduct
            return DataProduct.from_dict({**product.to_dict(), **self._world_metadata, 'name':self.name, 'data':product.data})
        return product


def load_world_project(entry, *modules, versions=None, base=None):
    """Build the observing project from its editable physical world modules."""
    from runpy import run_path
    from planner.client.project_inputs import apply_input_versions
    items = (base if base is not None else MissionProject(name='experiment')).to_dict()
    for filename in modules:
        sketch = run_path(str(Path(entry).with_name(filename)))['make_world']()
        items['items'].update(sketch.additional)
        for model in sketch.project.get_items():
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

    def __init__(self, models):
        from collections import Counter

        self.counts = Counter()
        self.names = {}
        self.calibrations = {}
        self.precedence = {}
        self.lines = []
        self.used = {'world', 'u', 'Path', 'WorldSketch'}

        def scan(key, value):
            if isinstance(value, dict):
                signature = self.signature(key, value)
                if signature:
                    self.counts[signature] += 1
                    if self.counts[signature] > 1:
                        return
                for field, child in value.items():
                    scan(field, child)
            elif isinstance(value, list):
                signature = self.signature(key, value)
                if signature:
                    self.counts[signature] += 1
                    if self.counts[signature] > 1:
                        return
                for child in value:
                    scan('', child)

        for model in models.values():
            scan('', model)

    @staticmethod
    def signature(key, value):
        if not key or not isinstance(value, (dict, list)):
            return None
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        return (key, encoded) if len(encoded) >= 180 else None

    def declare(self, key, value, stored):
        import keyword

        signature = (key, json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')))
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
        return self.names[signature]


def _screen_faces(config):
    return config.get('soap_payload', {}).get('geometry', {}).get('polygons', {}).get('parameters', [])


def _screen(state, configuration, *, authored):
    """Use each screen section's dimensions for its geometric area unless the face has its own area."""
    from astropy import units as u

    if not isinstance(state, dict) or not {'width_m', 'height_m', 'right_polygon_index'} <= state.keys():
        return None
    faces = _screen_faces(configuration)
    right = state['right_polygon_index']
    if type(right) is not int or not 0 < right < len(faces) or any(not isinstance(faces[i], dict) for i in (0, right)):
        return None
    dimensions = {}
    for key in ('width_m', 'height_m'):
        value = state[key]
        if isinstance(value, u.Quantity):
            value = float(value.to_value(u.m))
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            return None
        dimensions[key] = value
    area = dimensions['width_m'] * dimensions['height_m']
    for i in (0, right):
        face = faces[i]
        if authored:
            face.setdefault('area', area)
        elif face.get('area') == area:
            del face['area']
    physical = ('right_polygon_index', 'mass_model', 'shadow_model', 'thermal_qualification')
    return {**dimensions, **{key: state[key] for key in physical if key in state}}


def apply_screen_dimensions(original, edited):
    """Keep separately measured face areas when the instrument's section dimensions change on the board."""
    before = original.get('provenance', {}).get('screen')
    after = edited.get('provenance', {}).get('screen')
    if not isinstance(before, dict) or not isinstance(after, dict):
        return edited
    keys = ('width_m', 'height_m')
    if not all(key in before for key in keys) or all(before[key] == after.get(key) for key in keys):
        return edited
    old_config = original.get('scenario', {}).get('config', {})
    old_faces = _screen_faces(old_config)
    old = _screen(before, deepcopy(old_config), authored=False)
    if old is None:
        return edited
    result = deepcopy(edited)
    config = result['scenario']['config']
    faces = _screen_faces(config)
    area = old['width_m'] * old['height_m']
    for index in (0, old['right_polygon_index']):
        if index < len(faces) and old_faces[index].get('area') == area and faces[index].get('area') == area:
            del faces[index]['area']
    if _screen(after, config, authored=True) is None:
        raise PlannerError('WORLD_SOURCE_INVALID', 'Укажите положительные размеры секции экрана и правую грань')
    return result


def _model_fields(item):
    """Split scientific settings and transport information without copying physical values to a sidecar."""
    fields = deepcopy(item)
    _entity_defaults(fields)
    groups = fields.pop('goals', {})
    goals = groups.pop('items', {})
    if fields.get('type') != 'ExperimentIntent':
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
    original_screen=headers.get('model',{}).get('provenance',{}).get('screen')
    screen=_screen(original_screen, configuration, authored=False)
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
    separate_entries = key == 'objects' and isinstance(value, dict) and len(value) > 1
    def collection(left, parts, right):
        one = left + ', '.join(parts) + right
        if not parts or indent is None or (not separate_entries and '\n' not in one and len(one) + indent < 94):
            return one
        return left + '\n' + ',\n'.join(' ' * nested + part for part in parts) + ',\n' + ' ' * indent + right

    if shared and isinstance(value,dict) and 'registry_id' in value:
        measured = world_measurements.calibration_source(value, shared.calibrations, indent)
        if measured is not None:
            return measured
    if shared and key=='constraints' and isinstance(value,list) and value:
        pairs = world_program.precedence_records(value, shared.precedence)
        if pairs is not None:
            fields = world_program.sequence_fields(value)
            if fields is not None:
                args = [f'{field}={float(item.value)!r} * u.s' if field=='minimum_gap'
                        else f'{field}={_expression(item,stored,nested,shared,field)}'
                        for field,item in fields.items() if field in ('goals','immediate','minimum_gap')]
                return collection('world.sequence(', args, ')')
            rendered = []
            for fields in pairs:
                args = [f'{k}={v!r} * u.s' if k in ('minimum_gap','maximum_gap') else f'{k}={v!r}'
                        for k,v in fields.items()]
                rendered.append('world.precedence('+', '.join(args)+')')
            return collection('[', rendered, ']')
    if isinstance(value, dict):
        private = {k:v for k,v in value.items() if _TECHNICAL.search(k) or _OPAQUE.search(k)}
        parts = ['**' + defaults[0]] if defaults else []
        if defaults:
            private = {field:item for field,item in private.items() if field not in defaults[1]}
        if private:
            parts.append('**' + save(private))
        for key,item in value.items():
            if key in private or defaults and key in defaults[1]:
                continue
            if goal_row and key=='duration_s':
                parts.append(f"'exposure': {item!r} * u.s")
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
        common = None
        if shared and len(value)>=3 and all(isinstance(row,dict) for row in value):
            fields = {k:v for k,v in value[0].items() if k not in ('id','name','parameter_id','value','label')
                      and all(k in row and type(v) is type(row[k]) and row[k]==v for row in value[1:])}
            if len(fields)>=3:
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
    components, bindings = data['components'],data.get('model_bindings',[])
    if not components or [c['id'] for c in components]!=[b['component_id'] for b in bindings]:
        return None
    sketch = WorldSketch('layout',inputs={'items':models})
    mounts = {m['instrument_id']:m for m in data['mounts']}
    rows = []
    try:
        for component, binding in zip(components,bindings):
            identity, native = component['id'], binding['object_id']
            fields = {'model_name':binding['input_ref']}
            if native=='spacecraft':
                default = native
            else:
                role, native_id = native.split(':',1)
                if role not in ('station','source','instrument'):
                    return None
                fields[role] = native_id
                default = native_id
                if role=='instrument':
                    fields['on'] = mounts[identity]['carrier_id']
            if identity!=default:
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


def render_world(entity, models, *, explicit_models=False, input_file="physical_inputs.json", partial=False):
    """Return a portable world.py and its bound models. No user Python is executed."""
    data = entity['data']
    stored = []
    rows = {plural:method for method,plural in _ROWS.items()}
    body = []
    clock = {key:data[key] for key in ('system_id','epoch_utc','horizon_s') if key in data} if explicit_models else {}
    first = [_call('settings',clock,stored)] if clock else []
    shared = None
    if explicit_models:
        declared = {name:_model_fields(model) for name,model in models.items()}
        shared = _SharedFields({name:{**fields, 'goals':goals} for name,(fields, goals, _) in declared.items()})
        for model_name, (fields, goals, _) in declared.items():
            for key in ('epoch_utc','horizon_s'):
                if key in clock and fields.get(key)==clock[key]:
                    del fields[key]
            body.append(_call('model', fields, stored, shared))
            native_goals = [({'goal_key':key, **goal} if key!=goal['name'] else goal) for key,goal in goals.items()]
            for method, fields in world_program.goal_series(native_goals):
                body.append(_call(method, {**({'model_name':model_name} if len(models)>1 else {}), **fields}, stored, shared))
    placements = _placements(data,models) if explicit_models else None
    if placements:
        body.extend(_call('place',{k:v for k,v in fields.items() if k!='model_name' or len(models)>1},stored) for fields in placements)
    for key, value in data.items():
        if key == 'schema_version' or key in clock or placements and key in ('components','mounts','model_bindings'):
            continue
        if explicit_models and key=='constraints' and value and world_program.precedence_records(value,shared.precedence):
            body.append(_call('settings', {'constraints':value}, stored, shared))
            continue
        if key in rows and isinstance(value, list) and all(isinstance(row, dict) for row in value):
            if explicit_models and key=='observations':
                records = world_program.observations(value, models)
            elif explicit_models and key=='transfers':
                records = world_program.request_series(value, method='transfer')
            elif explicit_models and key=='model_bindings':
                records = world_program.model_bindings(value)
            else:
                records = ((rows[key], row) for row in value)
            body.extend(_call(method, {k:v for k,v in fields.items() if k!='model_name' or len(models)!=1 or method!='observe_goals'}, stored, shared) for method,fields in records)
            if value or key in _BASE:
                continue
        body.append(_call('settings', {key:value}, stored, shared))
    physical_inputs = {'type':'MissionProject', 'name':'experiment', 'items':models,
                       'world_fields':stored, 'world_name':entity['name']}
    sketch = WorldSketch(entity['name'], inputs=physical_inputs)
    sketch.definition = data
    for binding in data.get('model_bindings', []):
        if explicit_models or not str(binding.get('object_id', '')).startswith('instrument:'):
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
        args.append(f'inputs=Path(__file__).with_name({json.dumps(input_file)})')
    lines = (['from pathlib import Path'] if needed else []) + ['from astropy import units as u',
        'from planner import World', '', '', 'def make_world():',
        '    world = World.draft(' + ', '.join(args) + ')', *first, *(shared.lines if shared else []), *body, '    return world', '', '',
        'if __name__ == "__main__":', '    world = make_world()', '']
    if explicit_models:
        physical_inputs['items'] = {}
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
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and ast.unparse(node.func) == 'world.saved':
        if len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant) and type(node.args[0].value) is int:
            return sketch.saved(node.args[0].value)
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


def read_world_source(text, entity, models, *, physical_inputs=None, partial=False, templates=None):
    """Read declarations inside make_world without importing or calling a user's functions."""
    tree = world_templates.expanded(ast.parse(text), templates or {})
    explicit = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and isinstance(n.func.value, ast.Name) and n.func.value.id == 'world'
                   and n.func.attr == 'model' for n in ast.walk(tree))
    inputs = physical_inputs if physical_inputs is not None else render_world(entity, models, explicit_models=explicit)['physical_inputs']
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
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == 'world' and call.func.attr in (*_ROWS, 'settings', 'model', 'goal', 'goal_series', 'observe_goals', 'place', 'observe_series', 'transfer_series') and not call.args:
                fields = {}
                for key in call.keywords:
                    if key.arg is None:
                        fields.update(_value(key.value, sketch, names))
                    else:
                        fields[key.arg] = _value(key.value, sketch, names)
                getattr(sketch, call.func.attr)(**fields)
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
    native = {item.name:item.to_dict() for item in sketch.project.get_items()}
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
    if 'Path(__file__)' in generated and 'from pathlib import Path' not in result:
        marker = 'from planner import World' if 'from planner import World' in result else 'from planner.world_source import WorldSketch'
        result = result.replace(marker, 'from pathlib import Path\n'+marker, 1)
    return result
