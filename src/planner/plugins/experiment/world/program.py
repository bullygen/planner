"""Recognize and express structural relationships in observation programs."""

from copy import deepcopy
from dataclasses import dataclass
from itertools import groupby

from astropy import units as u

from planner.errors import PlannerError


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


def check_mode(name, observations, settings):
    """Check links in a named mode before applying it or emitting its Python call."""
    mode = settings.get('mode')
    if not isinstance(mode, str) or not mode.strip():
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Укажите режим измерений')
    on = settings.get('on', [])
    if not isinstance(on, list) or 'on' in settings and not on:
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Выберите рабочие экспозиции')
    scans = [*on, settings['reference']] if 'reference' in settings else on
    available = {row.get('id') for row in observations if name in row.get('instrument_ids', [])}
    if any(not isinstance(scan, str) or scan not in available for scan in scans):
        raise PlannerError('SYSTEM_INSTRUMENT_CARRIER_MISMATCH', f'Выберите экспозиции прибора «{name}»')
    if len(set(scans)) != len(scans):
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Выберите разные рабочие экспозиции и отдельную опору')


@dataclass(frozen=True)
class MountedReceiver(WorldComponent):
    """Edit a receiver in the physical model selected for this installation."""

    def configure(self, *, mode, on=None, reference=None, **parameters):
        """Set a measurement mode. Use exposures from this world or their declared names."""
        def exposure(scan):
            if isinstance(scan, Exposure) and any(receiver is self for receiver in scan.receivers):
                return scan.name
            return scan

        if on is not None:
            parameters['on'] = [exposure(scan) for scan in on] if isinstance(on, (tuple, list)) else on
        if reference is not None:
            parameters['reference'] = exposure(reference)
        check_mode(self.name, self.world.observations, dict(mode=mode, **parameters))
        self._configure(mode, parameters)

    def _configure(self, mode, parameters):
        from planner.domain.simulation.science import validate_measurement_model
        entry = self.model.scenario.config.get('system_instruments', {}).get(self.native, {})
        model = entry.get('measurement_model')
        if not model:
            raise PlannerError('INSTRUMENT_MODEL_REQUIRED', 'Для прибора не задана модель измерения')
        values = {k:v for k,v in model['parameters'].items() if k not in ('on', 'reference')}
        values.update(mode=mode, **parameters)
        entry['measurement_model'] = validate_measurement_model({**model, 'parameters': values})


def model_bindings(rows):
    """Keep the original binding order and name each shared input model once."""
    for model, records in groupby(rows, key=lambda row: row.get('input_ref')):
        group = list(records)
        if (len(group) > 1 and isinstance(model, str)
                and all(row.keys() == {'component_id', 'input_ref', 'object_id'}
                        and isinstance(row['component_id'], str) and isinstance(row['object_id'], str)
                        for row in group)):
            objects = {row['component_id']: row['object_id'] for row in group}
            if len(objects) == len(group):
                yield 'bind', {'input_ref': model, 'objects': objects}
                continue
        for row in group:
            yield 'bind', row


def goal_series(rows):
    """Preserve native goal order. Factor only settings that every goal in a series shares."""
    for _, iterator in groupby(rows, key=lambda row: row['kind']):
        series = list(iterator)
        if len(series) == 1:
            yield 'goal', series[0]
            continue
        def common(records):
            return {k:v for k,v in records[0].items()
                    if k not in ('name','goal_key') and all(k in r and r[k]==v for r in records[1:])}
        base = common(series)
        if 'parameters' not in base:
            shared = common([row.get('parameters', {}) for row in series])
            if shared:
                base['parameters'] = shared
        goals = []
        for row in series:
            own = {k:v for k,v in row.items() if k not in base}
            if 'parameters' in base:
                params = {k:v for k,v in row.get('parameters',{}).items() if k not in base['parameters']}
                if params:
                    own['parameters'] = params
            goals.append(own)
        yield 'goal_series', {**base, 'goals': goals}


def request_series(rows, *, method):
    """Describe exposures or deliveries with their common setup and one record per request."""
    if len(rows)>1:
        shared = {k:v for k,v in rows[0].items() if k!='id' and all(k in r and r[k]==v for r in rows[1:])}
        if shared:
            yield method+'_series', {**shared,'requests':[{k:v for k,v in r.items() if k not in shared} for r in rows]}
            return
    for row in rows:
        yield method, row


def observations(rows, models):
    """Join data requests to a native goal only when the identity, target and exposure agree."""
    def source(row):
        matches = [name for name,model in models.items()
                   if (goal:=model.get('goals',{}).get('items',{}).get(row.get('id'))) is not None
                   and goal['target_id']==row.get('target_id') and goal['duration_s']==row.get('duration_s')]
        extra = {k:v for k,v in row.items() if k not in ('id','duration_s','target_id')}
        return (matches[0], extra) if len(matches)==1 else None
    for link, group in groupby(rows, key=source):
        tasks = list(group)
        if link is not None:
            model, parameters = link
            yield 'observe_goals', {'model_name':model, 'goals':[row['id'] for row in tasks], **parameters}
        else:
            yield from request_series(tasks, method='observe')


def sequence(*, goals, immediate=(), minimum_gap=None, names=None, **fields):
    """Create successive precedence conditions. Immediate actions start as soon as the preceding action ends."""
    if len(goals)<2 or len(set(goals))!=len(goals) or set(immediate)-set(goals[1:]):
        raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Укажите порядок разных действий и допустимые стыки')
    result = []
    for before, after in zip(goals,goals[1:]):
        expression = {'kind':'precedence','before':before,'after':after}
        if minimum_gap is not None:
            expression['min_gap_s'] = float(minimum_gap.to_value(u.s))
        if after in immediate:
            expression['max_gap_s'] = 0.0
        result.append({'name':(names or {}).get(after,'before-'+after),'expression':expression,
                       'kind':'hard','approval_state':'draft', **deepcopy(fields)})
    return result


def sequence_fields(rows):
    """Use a sequence only if the resulting native constraints exactly reproduce all the given rows."""
    if not isinstance(rows,list) or len(rows)<2 or not all(isinstance(row,dict) for row in rows):
        return None
    expressions = [row.get('expression',{}) for row in rows]
    if not all(e.get('kind')=='precedence' and isinstance(e.get('before'),str) and isinstance(e.get('after'),str)
               and e.keys()<={'kind','before','after','min_gap_s','max_gap_s'} for e in expressions):
        return None
    if any(left['after']!=right['before'] for left,right in zip(expressions,expressions[1:])):
        return None
    goals = [expressions[0]['before'], *(e['after'] for e in expressions)]
    if len(set(goals))!=len(goals):
        return None
    fields = {k:v for k,v in rows[0].items() if k not in ('name','expression')}
    if fields.get('kind')=='hard':
        del fields['kind']
    if fields.get('approval_state')=='draft':
        del fields['approval_state']
    fields['goals'] = goals
    names = {e['after']:row['name'] for e,row in zip(expressions,rows) if row['name']!='before-'+e['after']}
    if names:
        fields['names'] = names
    immediate = [e['after'] for e in expressions if e.get('max_gap_s')==0]
    if immediate:
        fields['immediate'] = immediate
    if 'min_gap_s' in expressions[0]:
        fields['minimum_gap'] = expressions[0]['min_gap_s'] * u.s
    return fields if sequence(**fields)==rows else None


def edited_models(before, after, get):
    """Propagate a linked exposure, target or common clock to its native model."""
    new = after['data']
    old = before['data'] if before is not None else new
    original = {row['id']:row for row in old['observations']}
    linked = {row['input_ref'] for row in new.get('model_bindings',[])}
    models = {}
    if before is None:
        declared = after.get('provenance',{}).get('linked_goal_ids',[])
        if not isinstance(declared,list) or not all(isinstance(k,str) for k in declared):
            raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Укажите имена целей наблюдений')
        if not declared:
            return {}
        models = {n:get(n) for n in linked}
        original = {}
        for row in new['observations']:
            if row['id'] not in declared:
                continue
            goals = [m['goals']['items'][row['id']] for m in models.values() if row['id'] in m.get('goals',{}).get('items',{})]
            if len(goals)==1:
                g = goals[0]
                original[row['id']] = {**row,'target_id':g['target_id'],'duration_s':g['duration_s']}

    changed = {row['id']:row for row in new['observations'] if row['id'] in original
               and any(row.get(k)!=original[row['id']].get(k) for k in ('target_id','duration_s'))}
    clock = [key for key in ('epoch_utc','horizon_s') if key in old and key in new and old[key]!=new[key]]
    if not (clock or changed):
        return {}
    results = {}
    if not models:
        models = {n:get(n) for n in linked & {r['input_ref'] for r in old.get('model_bindings',[])}}
    for model, native in models.items():
        updated = deepcopy(native)
        for key in clock:
            if updated['scenario'].get(key)==old[key]:
                updated['scenario'][key] = new[key]
        for identity, edit in changed.items():
            prior = original[identity]
            matching = [n for n,m in models.items() if (g:=m.get('goals',{}).get('items',{}).get(identity))
                        and g['target_id']==prior['target_id'] and g['duration_s']==prior['duration_s']]
            if matching!=[model]:
                continue
            goal = updated['goals']['items'][identity]
            goal['duration_s'] = edit['duration_s']
            if edit['target_id']!=prior['target_id']:
                sources = {r['object_id'].removeprefix('source:') for r in new.get('model_bindings',[])
                           if r['component_id']==edit['target_id'] and r['input_ref']==model and r['object_id'].startswith('source:')}
                if len(sources)==1:
                    goal['target_id'] = sources.pop()
        if updated!=native:
            results[model] = updated
    return results


def precedence_records(rows, material):
    """Keep provenance by goal pair, exposing each physical limit in the program."""
    proposed = {}
    pairs = []
    for row in rows:
        if not isinstance(row,dict) or row.get('kind')!='hard':
            return None
        expression = row.get('expression',{})
        if (expression.get('kind')!='precedence' or not isinstance(expression.get('before'),str)
                or not isinstance(expression.get('after'),str)
                or expression.keys()-{'kind','before','after','min_gap_s','max_gap_s'}):
            return None
        before,after = expression['before'],expression['after']
        header = {k:v for k,v in row.items() if k!='expression'}
        if any(k not in ('name','kind','approval_state','owner','evidence_refs','provenance') for k in header):
            return None
        existing = proposed.get(before,{}).get(after,material.get(before,{}).get(after))
        if existing is not None and existing!=header:
            return None
        proposed.setdefault(before,{})[after] = header
        pairs.append({'before':before,'after':after,
                      **{alias:expression[k] for k,alias in (('min_gap_s','minimum_gap'),('max_gap_s','maximum_gap')) if k in expression}})
    for before,entries in proposed.items():
        material.setdefault(before,{}).update(entries)
    return pairs
