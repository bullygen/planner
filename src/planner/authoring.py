"""Build the observing world from the physical inputs selected by the author."""
from copy import deepcopy
from math import isfinite
from pathlib import Path

from planner.domain import Action, DataProduct, ExperimentIntent, MissionProject, ObservationGoal
from planner.domain.plans import (
    _apply_changes, available_goals, calendar_block, edit_schedule as edit_schedule, move_block, protected_actions,
    repeat_constraints, schedule_approximation, validate_calendar_changes,
)
from planner.plugins.experiment.world.files import input_file, world_headers
from planner.plugins.experiment.world.measurements import mounted_receiver
from planner.plugins.experiment.world import program
from planner.plugins.experiment.world.program import Exposure, MountedReceiver as MountedReceiver, WorldComponent

from planner.errors import PlannerError
from planner.domain.plans.exchange import export_schedule as export_schedule, import_schedule as import_schedule
from planner.plugins.experiment.composition import compose_experiment
from planner.plugins.parameters import FORMAT as PARAMETER_REGISTRY_FORMAT  # noqa: F401 - exported for the app catalogue


class _Placements:
    """Bind native objects to their actual world, including incomplete sketches."""

    def __init__(self, definition):
        self.definition = definition
        self._placed = {}

    @property
    def observations(self):
        return deepcopy(self.definition['observations'])

    def _component(self, model, name, native, title, kind, binding):
        if name in self._placed:
            raise PlannerError('WORLD_OBJECT_DUPLICATE', f'В мире уже есть объект «{name}»')
        role = program.COMPONENT_ROLES[kind]
        component_type = mounted_receiver if role == 'instrument' else WorldComponent
        component = component_type(name, native, model, self, role)
        self._placed[name] = component
        self.definition['components'].append(dict(id=name, kind=kind, roles=[role], title=title))
        bindings = self.definition.setdefault('model_bindings', [])
        bindings.append(dict(component_id=name, input_ref=model.name, object_id=binding))
        return component

    def _place(self, model, key, native, name, title):
        if key == 'spacecraft':
            return self._component(model, name or key, key, title or 'Космический телескоп', key, key)
        kind, label = ('ground_antenna', 'станции') if key == 'station' else ('sky_source', 'источника')
        catalog = model.snapshot.config[key + 's']
        entry = next((row for row in catalog if row[key + '_id'] == native), None)
        if entry is None:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'В модели «{model.name}» нет {label} «{native}»')
        return self._component(model, name or native, native, title or entry.get('name', native),
                               kind, key + ':' + native)

    def mount(self, instrument, *, on, name=None, title=None):
        """Use the installed receiver and its measured or declared mounting in this model."""
        self._require(on, 'carrier')
        model = on.model
        config = model.snapshot.config
        entry = config.get('system_instruments', {}).get(instrument)
        array_feed = config.get('svlbi_receivers', {}).get(instrument)
        if entry and entry.get('carrier_id', 'spacecraft') == on.native:
            mount, label = entry['mount'], entry['title']
        elif array_feed and array_feed['carrier'] == ('spacecraft' if on.native == 'spacecraft' else 'station:' + on.native):
            # The VLBI delay model uses the carrier's reference point and axes.
            mount, label = dict(position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.]), instrument
        else:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'На носителе «{on.name}» нет прибора «{instrument}»')
        receiver = self._component(model, name or instrument, instrument, title or label, 'receiver',
                                   'instrument:' + instrument)
        self.definition['mounts'].append(dict(instrument_id=receiver.name, carrier_id=on.name, **deepcopy(mount)))
        return receiver

    def _require(self, component, role):
        if not isinstance(component, WorldComponent) or component.world is not self or component.role != role:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'Выберите объект текущего мира с ролью {role}')


class World(_Placements):
    """Describe sources, carriers, mounted instruments and observations at the model epoch."""

    compose = staticmethod(compose_experiment)

    @staticmethod
    def draft(name=None, *, inputs=None, source=None):
        """Start a world whose physical bindings or observing requests can still be incomplete."""
        return WorldSketch(name, inputs=world_headers(inputs) if isinstance(inputs, dict) else inputs, source=source)

    @staticmethod
    def exposure_seconds(exposure):
        """Convert an exposure in Astropy units or accept an existing duration in seconds."""
        from astropy import units as u
        return float(exposure.to_value(u.s, equivalencies=None)) if isinstance(exposure, u.Quantity) else exposure

    def __init__(self, name, *, title, model):
        self.name = name
        self.title = title
        self.model = model
        super().__init__({'components': [], 'mounts': [], 'model_bindings': [], 'observations': []})

    def station(self, station_id, *, model=None, name=None, title=None):
        """Use a station from the selected input as an antenna carrier."""
        return self._place(self.model if model is None else model, 'station', station_id, name, title)

    def spacecraft(self, *, name='spacecraft', title='Космический телескоп', model=None):
        """Use the spacecraft body of a physical input as a carrier."""
        return self._place(self.model if model is None else model, 'spacecraft', None, name, title)

    def source(self, source_id, *, name=None, title=None, model=None):
        """Select a direction in the catalogue of a physical input."""
        return self._place(self.model if model is None else model, 'source', source_id, name, title)

    def observe(self, target, *, with_instrument, exposure, name):
        """Declare one scan with one or several receivers. A numerical exposure is in seconds."""
        self._require(target, 'target')
        receivers = with_instrument if isinstance(with_instrument, (list, tuple)) else [with_instrument]
        for receiver in receivers:
            self._require(receiver, 'instrument')
        duration = self.exposure_seconds(exposure)
        row = dict(id=name, target_id=target.name, instrument_ids=[r.name for r in receivers], duration_s=duration)
        self.definition['observations'].append(row)
        return Exposure(name, target, tuple(receivers))

    def build(self, *, observations=None, observation_edits=(), **options):
        """Return the native world accepted by MissionPlanner and the workbench."""
        from planner.domain.collection_overrides import apply_record_overrides
        scene = self.model.snapshot
        rows = self.definition['observations'] if observations is None else observations
        if observation_edits:
            rows = apply_record_overrides(rows, observation_edits)
        return self.compose(self.name, system_id=self.title, epoch_utc=scene.epoch_utc, horizon_s=scene.horizon_s,
            **{**self.definition, 'observations': rows}, **options)


class WorldSketch(_Placements):
    """Place objects and tasks first. Call build() when the physical fields are complete."""

    collections = ('components', 'mounts', 'connections', 'observations', 'transfers')

    def __init__(self, name=None, *, inputs=None, source=None):
        from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT
        self._directory = Path(source).parent if source is not None else None
        if inputs is not None and not isinstance(inputs, dict):
            raise PlannerError('WORLD_INPUT_MAPPING', 'Передайте словарь входных данных мира')
        inputs = inputs or {}
        self.name = name if name is not None else inputs.get('world_name', '')
        self.project = (MissionProject.from_dict({'name': 'experiment', 'items': deepcopy(inputs['items'])})
                        if inputs.get('items') else MissionProject(name='experiment'))
        self._saved = inputs.get('world_fields', [])
        self._input_files = {**inputs.get('registered_files', {}), **inputs.get('input_files', {})}
        self.additional = inputs.get('project_inputs', {})
        self._world_metadata = inputs.get('world_metadata', {})
        self._model_headers = inputs.get('model_headers', {})
        self._calibrations = inputs.get('calibrations', {})
        self._precedence = inputs.get('precedence', {})
        super().__init__({'schema_version': SYSTEM_FORMAT, **{key: [] for key in self.collections}})

    @staticmethod
    def defaults(kind):
        """Return independent MSB bookkeeping fields, leaving physical settings to the author."""
        from planner.domain import DOMAIN_TYPES

        entity = next((cls for cls in DOMAIN_TYPES if cls.__name__ == kind), None)
        if entity is None:
            raise PlannerError('WORLD_OBJECT_TYPE', 'Укажите тип объекта проекта')
        metadata = ('provenance', 'payload_refs', 'windows', 'blocks', 'decisions', 'initial_schedule',
                    'goal_reference_fields', 'block_id', 'artifacts', 'data_schema')
        return dict(type=kind, isactive=True, **{key: deepcopy(getattr(entity, key))
                                               for key in metadata if hasattr(entity, key)})

    def use(self, name, **parameters):
        """Configure this world with a shared instrument file and its physical parameter values."""
        from planner.plugins.experiment.world import templates as world_templates
        world_templates.use(self,self._directory,name,parameters)

    def model(self, **fields):
        """Declare a native model before adding its observing goals."""
        fields = deepcopy(fields)
        name = fields['name']
        if 'kind' in fields and 'type' not in fields:
            from planner.plugins.experiment.world import measurements
            header = self._model_headers.get(name, {})
            profile = {'type':'EngineProfile', 'name':name, **header.get('profile', {}), **fields.pop('engines')}
            groups = {'type':'Goals', 'name':'goals', **header.get('collection', {}), 'items':{}}
            snapshot = {'type':'ModelSnapshot', 'name':name, **header.get('snapshot',{}),
                        'domain':fields.pop('kind'), 'profile':profile}
            for key in ('epoch_utc','frame','time_scale','horizon_s','time_quantum_s','sandbox','config'):
                snapshot[key] = fields.pop(key) if key in fields else self.definition[key]
            records = header.get('configuration', {})
            if records:
                for record, row, key in measurements.configuration_records(snapshot['config']):
                    if record in records:
                        row.setdefault(key, deepcopy(records[record]))
            snapshot['seed'] = fields.pop('model_seed', fields.get('seed', 42))
            fields = {'type':'ExperimentIntent', **header.get('model',{}), **fields, 'snapshot':snapshot, 'goals':groups}
            if 'sunshade' in fields:
                screen = measurements.screen(fields.pop('sunshade'),snapshot['config'],authored=True)
                if screen is None:
                    raise PlannerError('WORLD_SCREEN_DIMENSIONS','Укажите размеры секций экрана и правую грань')
                origin=deepcopy(fields.get('provenance',{}))
                origin['screen']={**origin.get('screen',{}),**screen}
                fields['provenance']=origin
        if fields.get('type') == 'ExperimentIntent':
            model = ExperimentIntent.from_dict(fields)
        else:
            model = MissionProject.from_dict({'name': 'experiment', 'items': {name: fields}}).get_item(name)
        self.project.set_item(name, model)

    def _model_name(self, name):
        if name is not None:
            return name
        names = [item.name for item in self.project.get_all().values() if isinstance(item, ExperimentIntent)]
        if len(names)!=1:
            raise PlannerError('WORLD_MODEL_SELECTION','Выберите модель по имени')
        return names[0]

    def goal(self, *, model_name=None, goal_key=None, exposure=None, **fields):
        """Place one observing goal in the declared physical model."""
        model_name = self._model_name(model_name)
        model = self.project.get_item(model_name)
        if not isinstance(model, ExperimentIntent):
            raise PlannerError('WORLD_MODEL_SELECTION', 'Сначала объявите модель для цели')
        if exposure is not None:
            fields['duration_s'] = World.exposure_seconds(exposure)
        key = goal_key if goal_key is not None else fields['name']
        header = self._model_headers.get(model_name,{}).get('goals',{}).get(key,{})
        model.goals.set_item(key, ObservationGoal.from_dict({**header, **fields}))

    def goal_series(self, *, model_name=None, goals, **settings):
        """Set up a series of scans with common instrument settings and individual overrides."""
        for row in goals:
            fields = {**settings, **row}
            if 'parameters' in settings:
                fields['parameters'] = {**settings['parameters'], **row.get('parameters',{})}
            if 'duration_s' in row:
                fields.pop('exposure',None)
            if model_name is None:
                model_name = self._model_name(None)
            self.goal(model_name=model_name, **fields)

    def observe_goals(self, *, model_name=None, goals, **fields):
        """Observe the targets for their declared exposure with the selected instruments."""
        model_name = self._model_name(model_name)
        targets = self.project.get_item(model_name).goals.get_all()
        for identity in goals:
            if identity not in targets:
                raise PlannerError('GOAL_UNKNOWN', 'Выберите цель из объявленной модели', goal=identity)
            goal = targets[identity]
            self.observe(id=identity, target_id=goal.target_id, duration_s=goal.duration_s, **fields)

    def calibration(self, *, name, values, **fields):
        """Use physical quantities and limits with the source record of each instrument parameter."""
        from planner.plugins.experiment.world import measurements
        return measurements.calibration(self._calibrations,name,values,**fields)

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
        sequence = program.sequence(**fields)
        for index,row in enumerate(sequence):
            edge = row['expression']
            header = self._precedence.get(edge['before'],{}).get(edge['after'])
            if header is not None:
                sequence[index] = {**header,'expression':edge}
        return sequence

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

    def _session_basis(self, model):
        """Freeze only the equipment and scan properties inherited by a session."""
        from planner.domain.content import digest

        item = self.project.get_all().get(model) if isinstance(model, str) else None
        if not isinstance(item, ExperimentIntent):
            raise PlannerError('WORLD_SESSION_MODEL_MISSING', 'Укажите объявленную модель сеанса', model=model)
        data = item.to_dict()
        scene = data['snapshot']
        scans = data['goals'].pop('items')
        stations = scene['config'].get('stations')
        if not stations or 'scan-1' not in scans:
            raise PlannerError('WORLD_SESSION_TEMPLATE_MISSING', 'Для сеанса нужны станции и образец скана scan-1')
        scan = {k:v for k,v in scans['scan-1'].items() if k not in ('duration_s', 'target_id', 'name')}
        for row in stations:
            row.pop('settle_s', None)
        scene.pop('horizon_s')
        scene.pop('seed')
        data.pop('seed')
        return data, scan, digest([data, scan])

    def session(self, *, model, horizon_s, exposure_s, settle_s, targets, seed, name=None, basis=None):
        """Create an independent scan series from a named instrument, with its own clock and targets."""
        data, scan, actual = self._session_basis(model)
        if basis is not None and actual != basis:
            raise PlannerError('WORLD_SESSION_BASIS_CHANGED', 'Изменилось общее оборудование сеансов. '
                'Отделите сеансы на доске или явно обновите их основу в Python', model=model)
        if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and t.strip() for t in targets):
            raise PlannerError('WORLD_SESSION_TARGETS_INVALID', 'Перечислите имена источников в порядке сканов')
        if type(seed) is not int:
            raise PlannerError('WORLD_SESSION_SEED_INVALID', 'Укажите целое начальное значение генератора')
        for field, value in (('horizon_s', horizon_s), ('exposure_s', exposure_s), ('settle_s', settle_s)):
            if (not (type(value) is int or type(value) is float and isfinite(value))
                    or value < 0 or value == 0 and field != 'settle_s'):
                raise PlannerError('WORLD_SESSION_TIME_INVALID', 'Проверьте длительность в секундах', field=field)
        data['name'] = model if name is None else name
        data['seed'] = seed
        data['snapshot'].update(horizon_s=horizon_s, seed=seed)
        for row in data['snapshot']['config']['stations']:
            row['settle_s'] = settle_s
        data['goals']['items'] = {f'scan-{i}': dict(deepcopy(scan), name=f'scan-{i}', duration_s=exposure_s,
                                                     target_id=target) for i, target in enumerate(targets, 1)}
        return data

    def input_file(self, name):
        """Select a registered measurement file by its project name, without opening a host path."""
        return input_file(self._input_files, name)

    def saved(self, index):
        """Read a field stored with the original input models."""
        return deepcopy(self._saved[index])

    def settings(self, **fields):
        self.definition.update(fields)

    def component(self, **fields):
        """Declare a standard component by type and title, or specify all roles explicitly."""
        if len(fields) == 2 and 'title' in fields:
            kind, = fields.keys() - {'title'}
            if kind in program.COMPONENT_ROLES:
                fields = dict(id=fields[kind], kind=kind, roles=[program.COMPONENT_ROLES[kind]], title=fields['title'])
        self.definition['components'].append(fields)

    def _carrier_id(self, model_name, instrument):
        config = self.project.get_item(model_name).snapshot.config
        return config.get('system_instruments', {}).get(instrument, {}).get('carrier_id')

    def place(self, *, model_name=None, station=None, source=None, instrument=None, on=None, name=None, title=None):
        """Place one native component using the same station, target and mount operations as World."""
        model_name = self._model_name(model_name)
        native = self.project.get_item(model_name)
        if native is None or sum(v is not None for v in (station,source,instrument))>1:
            raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Выберите один объект существующей модели')
        if instrument is None:
            key = 'station' if station is not None else 'source' if source is not None else 'spacecraft'
            return self._place(native, key, station if station is not None else source, name, title)
        carrier = self._placed.get(self._carrier_id(model_name, instrument) if on is None else on)
        if carrier is None:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', 'Сначала разместите носитель прибора')
        if carrier.model.name != model_name:
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Выберите прибор модели носителя')
        return super().mount(instrument, on=carrier, name=name, title=title)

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
            if 'duration_s' not in row:
                row.setdefault('exposure', exposure)
            self.observe(**row)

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
        return mounted_receiver(name, native, model, self, 'instrument')

    def build(self):
        product = World.compose(self.name, **{k:v for k,v in self.definition.items() if k!='schema_version'})
        if self._world_metadata:
            return DataProduct.from_dict({**product.to_dict(), **self._world_metadata, 'name':self.name, 'data':product.data})
        return product


def point_receiver(world, model, receiver, *, quaternion_wxyz, title, measurement):
    """Align a mounted detector and update its label and response in the native model and world.

    The world can be a new system definition under construction or a native world product.
    The input model identifies the carrier when multiple spacecraft have the same instrument.
    """
    from planner.plugins.experiment.spacecraft.system_program import validate_instruments

    definition = world.data if hasattr(world, 'data') else world
    binding, = [b for b in definition['model_bindings']
                if b['input_ref'] == model.name and b['object_id'] == 'instrument:' + receiver]
    component, = [row for row in definition['components'] if row['id'] == binding['component_id']]
    mounting, = [row for row in definition['mounts'] if row['instrument_id'] == binding['component_id']]
    instruments = model.snapshot.config['system_instruments']
    detector = deepcopy(instruments[receiver])
    detector.update(title=title, pointing_frame='mounted', measurement_model=deepcopy(measurement))
    detector['mount']['quaternion_wxyz'] = list(quaternion_wxyz)
    validate_instruments({**instruments, receiver: detector})
    instruments[receiver] = detector
    mounting['quaternion_wxyz'] = detector['mount']['quaternion_wxyz'].copy()
    component['title'] = title


def _program_requests(plan, program):
    from planner.domain.content import digest
    from planner.domain.mission.program_origin import validate_program_origin

    validate_program_origin(plan)
    stamp = plan.snapshot.provenance.get('system_program')
    raw = program.to_dict() if isinstance(program, DataProduct) else program
    if (not isinstance(stamp, dict) or not isinstance(raw, dict) or raw.get('type') != 'DataProduct'
            or raw.get('name') != stamp.get('system_name') or digest(raw.get('data')) != stamp.get('system_hash')):
        raise PlannerError('CALENDAR_PROGRAM_SOURCE_MISSING', 'В исходной ревизии нет закреплённой программы этого варианта')
    return raw, _requests_by_goal(stamp)


def _requests_by_goal(stamp):
    requests = {}
    for key in ('observation_goals', 'transfer_goals'):
        for request, goals in stamp.get(key, {}).items():
            for goal in goals:
                requests.setdefault(goal, []).append(request)
    return requests


def calendar_locked_actions(plan):
    """Return the names of actions that the operator cannot move individually."""

    stamp = plan.snapshot.provenance.get('system_program')
    requests = _requests_by_goal(stamp) if stamp is not None else None
    locked = protected_actions(plan)
    locked.update(a.name for a in plan.actions if a.block_id is not None
                  or requests is not None and len(requests.get(a.goal_id, ())) != 1)
    return locked


def _observation_templates(plan, raw, requests):
    observations = {row['id']: row for row in raw['data']['observations']}
    mapping = plan.snapshot.provenance['system_program']['observation_goals']
    return {key: observations[name] for key, names in requests.items() if len(names) == 1
            for name in names if name in observations and len(mapping[name]) == 1}


def schedule_slots(plan, *, program=None, blocks=None):
    """Offer unplaced goals or repeatable observations from the selected world."""
    from planner.runtime.system.timing import request_windows
    if program is None:
        if 'system_program' in plan.snapshot.provenance:
            raise PlannerError('CALENDAR_PROGRAM_SOURCE_MISSING', 'Откройте исходную программу наблюдений')
        goals = available_goals(plan)
    else:
        goals = _observation_templates(plan, *_program_requests(plan, program))

    def windows(goal):
        if program is not None and 'start_s' in goals[goal.name]:
            return request_windows(goals[goal.name])
        return goal.windows

    placed = {a.goal_id for a in plan.actions}
    slots = [dict(goal_id=g.name, kind=g.kind, target_id=g.target_id, resources=list(g.resources),
                 repeat=program is not None or g.name in placed,
                 duration_s=g.duration_s, windows=[[w.start_s,w.end_s] for w in windows(g)])
            for g in plan.goals.get_items() if g.name in goals]
    if program is None:
        for key in blocks or {}:
            try:
                slots.append(calendar_block(plan, key, blocks)[2])
            except PlannerError:
                continue  # Incompatible templates are not offered in this project revision.
    return slots


def _add_observations(plan, raw, requests, changes):
    insertions = [c for c in changes if 'insert' in c]
    if not insertions:
        return
    templates = _observation_templates(plan, raw, requests)
    used = {a.name for a in plan.actions} | set(plan.goals.get_all())
    used.update(row['id'] for key in ('observations','transfers') for row in raw['data'][key])
    for change in insertions:
        key, patch = change['action_id'], change['patch']
        goal = change['insert'].get('goal_id')
        if goal not in templates or key in used:
            raise PlannerError('WORLD_REQUEST_NAME', 'Выберите наблюдение и новое имя заявки')
        if patch['start_s'] < plan.snapshot.config.get('past_until_s', 0.):
            raise PlannerError('LOCKED_PLAN', 'Прошедшее время закрыто для вставки')
        yield dict(id=key,request_id=templates[goal]['id'],start_s=patch['start_s'],
                   duration_s=patch.get('duration_s',plan.goals.get(goal).duration_s))


def preview_reschedule(plan, *, action_id, changes, program=None, blocks=None):
    """Compare nearby starts on the full draft. Do not execute L3 or publish a plan."""
    import math
    from planner.domain.preferences import soft_preferences
    from planner.plugins.scheduler.checker import inspect_structure
    from planner.runtime.system.timing import request_windows

    validate_calendar_changes('preview', changes)
    base = schedule_approximation(plan)
    source = next((a for a in base.actions if a.name == action_id), None)
    past = plan.snapshot.config.get('past_until_s', 0.)
    locked = protected_actions(plan)
    if source and action_id in locked:
        raise PlannerError('LOCKED_PLAN', 'Закреплённое действие или прошлое менять нельзя')
    placements = {c['action_id'] for c in changes if 'block_name' in c.get('insert', {})}
    edits = changes if program is None else [c for c in changes if 'insert' not in c]
    draft, templates = _apply_changes(plan if placements else base, edits, name='preview', blocks=blocks)
    step = draft.snapshot.time_quantum_s
    movable, grid_errors = [], []
    if program is not None:
        raw, requests = _program_requests(plan, program)
        rows = {r['id']:r for r in [*raw['data']['observations'], *raw['data']['transfers']]}
        for addition in _add_observations(plan, raw, requests, changes):
            key, request = addition['id'], addition['request_id']
            goal = draft.goals.get(plan.snapshot.provenance['system_program']['observation_goals'][request][0]).clone()
            repeat_constraints(draft.snapshot.config.get('constraints', []), goal.name, key,
                               goal.parameters.get('predicates', {}))
            goal.name = key
            draft.goals.add(goal)
            requests[key] = [request]
            draft.actions.append(Action(name=key, goal_id=key, kind=goal.kind, target_id=goal.target_id,
                resources=goal.resources, parameters=goal.parameters, start_s=addition['start_s'], duration_s=addition['duration_s']))
        changed = {c['action_id'] for c in changes} | {action_id}
        for action in draft.actions:
            names = requests.get(action.goal_id, [])
            if action.name not in changed:
                if len(names) == 1 and action.name not in locked:
                    movable.append(action.name)
                continue
            if len(names) != 1:
                raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Выберите действие одной исходной заявки')
            request = rows[names[0]]
            goal = draft.goals.get(action.goal_id)
            if 'start_s' in request:
                goal.windows = request_windows(request)
            goal.duration_s = action.duration_s
            if abs(action.duration_s/step - round(action.duration_s/step)) > 1e-8:
                grid_errors.append({'message':'Длительность заявки не совпадает с сеткой времени',
                                    'actions':[action.name], 'interval_s':[]})
    if action_id in placements:
        target = next(b for b in draft.blocks if b.name == action_id)
        _, states, slot = templates[target.node.name]
        windows, duration = slot['windows'], slot['duration_s']
        members, goals = set(target.action_map.values()), set(target.goal_map.values())
    else:
        target = next((a for a in draft.actions if a.name == action_id), None)
        if target is None or target.block_id in placements:
            raise PlannerError('ACTION_NOT_FOUND', 'Выберите действие или весь блок')
        windows = [[w.start_s,w.end_s] for w in draft.goals.get(target.goal_id).windows]
        duration = target.duration_s
        members, goals = {action_id}, {target.goal_id}
    preferences = soft_preferences(draft.snapshot, draft.goals.get_items(), draft.blocks)
    related = {r.reference: r.name for r in preferences if not goals.isdisjoint(r.goal_ids)}
    draft_rules = {soft_preferences: preferences}

    def evaluate(schedule, start, span):
        # Only the single-scan draft keeps the same block origins at every start.
        violations = inspect_structure(schedule, _draft_rules=draft_rules if schedule is draft else None)
        rules = []
        for row in schedule.diagnostics.get('soft_constraints', {}).get('rules', []):
            if row['constraint_ref'] in related:
                rules.extend({'name': related[row['constraint_ref']], 'value': sample['value']}
                             for sample in row['samples'] if sample['action_id'] in members or row['kind'] == 'precedence')
        extra = grid_errors if schedule is not base else []
        conflicts = extra + [{'message':v.message, 'actions':v.activity_ids, 'interval_s':v.time_range}
                             for v in sorted(violations, key=lambda v:members.isdisjoint(v.activity_ids))[:20]]
        return {'start_s':start, 'duration_s':span, 'rules':rules,
                'suitability':math.prod(r['value'] for r in rules) if rules else None,
                'conflicts':conflicts[:20], 'conflict_count':len(violations)+len(extra)}

    center = target.start_s
    if not past <= center <= draft.snapshot.horizon_s:
        raise PlannerError('HORIZON', 'Укажите начало внутри горизонта')
    # Always include the requested instant, even between grid points. Never round the edit.
    index = round(center / step)
    times = {center}
    if source:
        times.add(source.start_s)
    times.update(round((index + n) * step, 12) for n in range(-5, 6))
    for left, right in sorted(windows, key=lambda w:abs(w[0]-center))[:2]:
        times.update((math.ceil(left/step)*step, math.floor((right-duration)/step)*step))
    starts = []
    for t in sorted(times):
        if past <= t <= draft.snapshot.horizon_s:
            if action_id in placements:
                if not any(left <= t and t+duration <= right+1e-8 for left, right in windows):
                    continue
                sample = move_block(draft, action_id, t, states.get(t, {}), name='preview')
            else:
                target.start_s = t
                sample = draft
            starts.append(evaluate(sample, t, duration))
    return {'original':evaluate(base, source.start_s, source.duration_s) if source else None,
            'starts':starts, 'movable':movable, 'windows':windows, 'quantum_s':step}


def revise_observations(plan, program, *, name, changes, movable=None):
    """Set requested times. With a movable list, preserve all other scheduled requests."""
    from planner.plugins.experiment.composition import revise_program_times

    validate_calendar_changes(name, changes)
    raw, requests = _program_requests(plan, program)
    actions = {a.name:a for a in plan.actions}
    past = plan.snapshot.config.get('past_until_s', 0)
    locked = protected_actions(plan)
    timings = {}
    additions = list(_add_observations(plan, raw, requests, changes))
    for change in changes:
        if 'insert' in change:
            continue
        action = actions.get(change['action_id'])
        matches = requests.get(action.goal_id, []) if action else []
        if len(matches) != 1:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Действию должно соответствовать одно исходное задание')
        if action.name in locked:
            raise PlannerError('LOCKED_PLAN', 'Зафиксированное действие или прошлое менять нельзя')
        patch = change['patch']
        timing = (patch.get('start_s', action.start_s), patch.get('duration_s', action.duration_s))
        if timing[0] < past:
            raise PlannerError('LOCKED_PLAN', 'Будущее действие нельзя перенести в зафиксированное прошлое')
        if matches[0] in timings and timings[matches[0]] != timing:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Разные правки одного исходного задания несовместимы')
        timings[matches[0]] = timing
    if movable is not None:
        if not isinstance(movable, list) or not all(isinstance(k, str) and k in actions for k in movable):
            raise PlannerError('WORLD_SCHEDULABLE_ACTIONS', 'Укажите действия, для которых можно подобрать время')
        free = set(movable)
        for action in plan.actions:
            matches = requests.get(action.goal_id, [])
            if action.name in free:
                if action.name in locked:
                    raise PlannerError('LOCKED_PLAN', 'Закреплённое действие или прошлое менять нельзя')
                if len(matches) != 1 or matches[0] in timings:
                    raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Нельзя одновременно задать время и разрешить его подбор')
                timings[matches[0]] = (None, action.duration_s)
            elif len(matches) == 1:
                timings.setdefault(matches[0], (action.start_s, action.duration_s))
    return revise_program_times(DataProduct.from_dict(raw), name=name, timings=timings, additions=additions)


def spacecraft_parameter_fields(product):
    """List the spacecraft model fields with their units and documented values."""
    from planner.plugins.parameters import read_registry
    from planner.plugins.twin.spacecraft.telemetry.passport import BINDINGS

    registry = read_registry(product)
    fields = []
    for record in registry.parameters:
        binding = BINDINGS.get(record.parameter_id)
        if binding is not None:
            value = None if record.value is None or record.source_kind == 'unknown' else record.require_value(binding.unit)
            fields.append({'label': record.label, 'unit': binding.unit, 'value': value, 'path': list(binding.path),
                           'source': record.source_kind, 'reason': record.unknown_reason})
    return {'configuration_id': registry.configuration_id, 'revision': registry.revision,
            'registry_id': registry.registry_id, 'fields': fields}
