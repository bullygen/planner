"""Build the observing world from the physical inputs selected by the author."""
from copy import deepcopy
from dataclasses import dataclass

from planner.errors import PlannerError
from planner.plugins.experiment.composition import compose_experiment
from planner.plugins.parameters import FORMAT as PARAMETER_REGISTRY_FORMAT  # noqa: F401 - exported for the app catalogue


@dataclass(frozen=True)
class WorldComponent:
    """A component of one world and its corresponding object in a physical model."""
    name: str
    native: str
    model: object
    world: object
    role: str


@dataclass(frozen=True)
class Exposure:
    """A named observation with its participants and target."""
    name: str
    target: WorldComponent
    receivers: tuple


class MountedReceiver(WorldComponent):
    """Edit a receiver in the physical model selected for this installation."""

    def _radiometer(self):
        config = self.model.scenario.config
        profile = config.get('science', {}).get('radiometer', {})
        entry = config.get('system_instruments', {}).get(self.native, {})
        bands = entry.get('observation_contract', {}).get('instrument', {}).get('bands', [])
        if len(bands) != 1 or bands[0] not in profile.get('receivers', {}):
            raise PlannerError('RECEIVER_CONFIGURATION_INVALID', f'Для прибора «{self.name}» требуется радиометр с одной известной полосой')
        return profile, bands[0]

    @property
    def sefd(self):
        from astropy import units as u
        from planner.plugins.parameters import ParameterRegistry
        profile, band = self._radiometer()
        registry = ParameterRegistry.from_dict(profile['parameter_registry'])
        return registry.get(profile['receivers'][band]['sefd']).require_value('Jy') * u.Jy

    @sefd.setter
    def sefd(self, value):
        from astropy import units as u
        from dataclasses import replace
        from planner.plugins.parameters import ParameterRegistry
        profile, band = self._radiometer()
        registry = ParameterRegistry.from_dict(profile['parameter_registry'])
        record = registry.get(profile['receivers'][band]['sefd'])
        measured = value if isinstance(value, u.Quantity) else u.Quantity(value, u.Jy)
        if measured <= 0 * u.Jy:
            raise PlannerError('RADIOMETER_INPUT_INVALID', f'Для прибора «{self.name}» нужна положительная SEFD в Ян')
        changed = replace(record, value=float(measured.to_value(record.unit, equivalencies=None)))
        records = tuple(changed if row.parameter_id == record.parameter_id else row for row in registry.parameters)
        profile['parameter_registry'] = replace(registry, parameters=records).to_dict()

    def spectrum(self, *, on, reference):
        """Use one measured reference for each selected science exposure."""
        from planner.plugins.science.spacecraft.radiometer_model import assign_reference
        profile, band = self._radiometer()
        for scan in (*on, reference):
            if not isinstance(scan, Exposure) or not any(receiver is self for receiver in scan.receivers):
                raise PlannerError('SYSTEM_INSTRUMENT_CARRIER_MISMATCH', f'Выберите экспозиции прибора «{self.name}»')
        assign_reference(profile, band=band, on=on, reference=reference)


class World:
    """Describe sources, carriers, mounted instruments and observations at the model epoch."""

    compose = staticmethod(compose_experiment)

    @staticmethod
    def draft(name=None, *, inputs=None):
        """Start a world whose physical bindings or observing requests can still be incomplete."""
        from planner.world_source import WorldSketch
        return WorldSketch(name, inputs=inputs)

    @staticmethod
    def exposure_seconds(exposure):
        """Convert an exposure in Astropy units or accept an existing duration in seconds."""
        from astropy import units as u
        return float(exposure.to_value(u.s, equivalencies=None)) if isinstance(exposure, u.Quantity) else exposure

    def __init__(self, name, *, title, model):
        self.name = name
        self.title = title
        self.model = model
        self._components = {}
        self._bindings = []
        self._mounts = []
        self._observations = []

    def _component(self, model, name, native, title, kind, role, binding):
        if name in self._components:
            raise PlannerError('WORLD_OBJECT_DUPLICATE', f'В мире уже есть объект «{name}»')
        self._components[name] = dict(id=name, kind=kind, roles=[role], title=title)
        self._bindings.append(dict(component_id=name, input_ref=model.name, object_id=binding))
        component_type = MountedReceiver if role == 'instrument' else WorldComponent
        return component_type(name, native, model, self, role)

    def station(self, station_id, *, model=None, name=None, title=None):
        """Use a station from the selected input as an antenna carrier."""
        model = self.model if model is None else model
        station = next((r for r in model.scenario.config['stations'] if r['station_id'] == station_id), None)
        if station is None:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'В модели «{model.name}» нет станции «{station_id}»')
        return self._component(model, name or station_id, station_id, title or station.get('name', station_id),
                               'ground_antenna', 'carrier', 'station:' + station_id)

    def spacecraft(self, *, name='spacecraft', title='Космический телескоп', model=None):
        """Use the spacecraft body of a physical input as a carrier."""
        model = self.model if model is None else model
        return self._component(model, name, 'spacecraft', title, 'spacecraft', 'carrier', 'spacecraft')

    def source(self, source_id, *, name=None, title=None, model=None):
        """Select a direction in the catalogue of a physical input."""
        model = self.model if model is None else model
        source = next((r for r in model.scenario.config['sources'] if r['source_id'] == source_id), None)
        if source is None:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'В модели «{model.name}» нет источника «{source_id}»')
        return self._component(model, name or source_id, source_id, title or source.get('name', source_id),
                               'sky_source', 'target', 'source:' + source_id)

    def mount(self, instrument, *, on, name=None, title=None):
        """Use the installed receiver and its measured or declared mounting in this model."""
        self._require(on, 'carrier')
        model = on.model
        config = model.scenario.config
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
                                   'instrument', 'instrument:' + instrument)
        self._mounts.append(dict(instrument_id=receiver.name, carrier_id=on.name, **deepcopy(mount)))
        return receiver

    def _require(self, component, role):
        if not isinstance(component, WorldComponent) or component.world is not self or component.role != role:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', f'Выберите объект текущего мира с ролью {role}')

    def observe(self, target, *, with_instrument, exposure, name):
        """Declare one scan with one or several receivers. A numerical exposure is in seconds."""
        self._require(target, 'target')
        receivers = with_instrument if isinstance(with_instrument, (list, tuple)) else [with_instrument]
        for receiver in receivers:
            self._require(receiver, 'instrument')
        duration = self.exposure_seconds(exposure)
        row = dict(id=name, target_id=target.name, instrument_ids=[r.name for r in receivers], duration_s=duration)
        self._observations.append(row)
        return Exposure(name, target, tuple(receivers))

    @property
    def observations(self):
        """Read a copy of the proposed observing program."""
        return deepcopy(self._observations)

    def build(self, *, observations=None, observation_edits=(), **options):
        """Return the native world accepted by MissionPlanner and the workbench."""
        from planner.domain.collection_overrides import apply_record_overrides
        scene = self.model.scenario
        rows = self._observations if observations is None else observations
        if observation_edits:
            rows = apply_record_overrides(rows, observation_edits)
        return self.compose(self.name, system_id=self.title, epoch_utc=scene.epoch_utc, horizon_s=scene.horizon_s,
            components=self._components.values(), model_bindings=self._bindings, mounts=self._mounts, observations=rows, **options)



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
    instruments = model.scenario.config['system_instruments']
    detector = deepcopy(instruments[receiver])
    detector.update(title=title, pointing_frame='mounted', measurement_model=deepcopy(measurement))
    detector['mount']['quaternion_wxyz'] = list(quaternion_wxyz)
    validate_instruments({**instruments, receiver: detector})
    instruments[receiver] = detector
    mounting['quaternion_wxyz'] = detector['mount']['quaternion_wxyz'].copy()
    component['title'] = title


def revise_observations(plan, program, *, name, changes):
    """Apply calendar edits to the source requests of a schedule and keep the original windows."""
    from planner.domain import DataProduct
    from planner.domain.content import digest
    from planner.domain.program_origin import validate_program_origin
    from planner.domain.run_outputs import validate_calendar_changes
    from planner.plugins.experiment.composition import revise_program_times

    validate_calendar_changes(name, changes)
    validate_program_origin(plan)
    stamp = plan.scenario.provenance.get('system_program')
    raw = program.to_dict() if isinstance(program, DataProduct) else program
    if (not isinstance(stamp, dict) or not isinstance(raw, dict) or raw.get('type') != 'DataProduct'
            or raw.get('name') != stamp.get('system_name') or digest(raw.get('data')) != stamp.get('system_hash')):
        raise PlannerError('CALENDAR_PROGRAM_SOURCE_MISSING', 'В исходной ревизии нет закреплённой программы этого варианта')
    actions = {a.name: a for a in plan.actions}
    requests = {}
    for key in ('observation_goals', 'transfer_goals'):
        for request, goals in stamp.get(key, {}).items():
            for goal in goals:
                requests.setdefault(goal, []).append(request)
    past = plan.scenario.config.get('past_until_s', 0)
    timings = {}
    for change in changes:
        action = actions.get(change['action_id'])
        matches = requests.get(action.goal_id, []) if action else []
        if len(matches) != 1:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Действию должно соответствовать одно исходное задание')
        if action.locked or action.start_s < past:
            raise PlannerError('LOCKED_PLAN', 'Зафиксированное действие или прошлое менять нельзя')
        patch = change['patch']
        timing = (patch.get('start_s', action.start_s), patch.get('duration_s', action.duration_s))
        if timing[0] < past:
            raise PlannerError('LOCKED_PLAN', 'Будущее действие нельзя перенести в зафиксированное прошлое')
        if matches[0] in timings and timings[matches[0]] != timing:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Разные правки одного исходного задания несовместимы')
        timings[matches[0]] = timing
    return revise_program_times(DataProduct.from_dict(raw), name=name, timings=timings)


def spacecraft_parameter_fields(product):
    """List the spacecraft model fields with their units and documented values."""
    from planner.plugins.parameters import read_registry
    from planner.plugins.twin.spacecraft.spacecraft_passport import BINDINGS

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
