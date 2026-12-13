"""One complete calendar in SI seconds. Only edits can cross into the target project."""

import json

from planner.domain.content import content_identity, digest, json_bytes
from planner.domain.plans import edit_schedule, protected_actions, validate_calendar_changes
from planner.errors import PlannerError

MAX_SCHEDULE_BYTES = 4 * 1024**2
_EDITABLE = ('start_s', 'duration_s', 'locked')
_SOURCE = {'job', 'step', 'revision', 'variant', 'plan', 'plan_fingerprint', 'object',
           'publication_sha256', 'schedule_sha256'}


def _context(plan, program):
    scene = plan.scenario
    world = scene.to_dict()
    # Local names and job receipts are not physical inputs.
    world.pop('name')
    stamp = world.pop('provenance', {}).get('system_program', {})
    # GDS repair records an empty list even when the input declared no locks.
    world['config'].setdefault('locked_actions', [])
    data = program.to_dict() if hasattr(program, 'to_dict') else program
    if data is not None or stamp:
        if (not isinstance(data, dict) or data.get('type') != 'DataProduct'
                or data.get('name') != stamp.get('system_name') or digest(data.get('data')) != stamp.get('system_hash')):
            raise PlannerError('CALENDAR_PROGRAM_SOURCE_MISSING', 'Проверьте исходную программу выбранного расписания')
        data = data['data']
    goals = {g.name: g.to_dict() for g in plan.goals.get_items()}
    return dict(format='aps-schedule-1.0', epoch_utc=scene.epoch_utc, time_scale=scene.time_scale, time_unit='s',
                horizon_s=scene.horizon_s, quantum_s=scene.time_quantum_s,
                world_digest=digest([content_identity(world), stamp.get('system_hash')]), program=data,
                participants=sorted({key for goal in goals.values() for key in goal['resources']}),
                constraints=world['config'].get('constraints', []), goals=goals,
                blocks=[block.to_dict() for block in plan.blocks])


def _size(content):
    if not isinstance(content, bytes) or len(content) > MAX_SCHEDULE_BYTES:
        raise PlannerError('INPUT_INVALID', 'Нужен файл расписания JSON до 4 МиБ')


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError('duplicate key')
    return row


def _validate(plan, source, changes, movable, blocks):
    if (not isinstance(source, dict) or source.keys() - _SOURCE
            or any(v is not None and not isinstance(v, str) for v in source.values())):
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Проверьте описание исходного расчёта')
    validate_calendar_changes('schedule', changes)
    names = {a.name for a in plan.actions}
    if any(c['action_id'] in names or 'goal_id' in c['insert'] and c['insert']['goal_id'] not in plan.goals.items
           for c in changes if 'insert' in c):
        raise PlannerError('INPUT_INVALID', 'Выберите цель этого плана и свободное имя действия')
    affected = {c['action_id'] for c in changes}
    if movable is not None and (not isinstance(movable, list) or not all(isinstance(k, str) for k in movable)
            or len(set(movable)) != len(movable) or not set(movable) <= names - affected):
        raise PlannerError('INPUT_INVALID', 'Выберите разные действия для правки и подбора времени')
    if ((affected | set(movable or ())) & protected_actions(plan)
            or any(c['patch'].get('start_s', plan.scenario.horizon_s) < plan.scenario.config.get('past_until_s', 0.)
                   for c in changes)):
        raise PlannerError('LOCKED_PLAN', 'Закреплённые действия и прошлое должны остаться без изменений')
    if any('block_name' in c.get('insert', {}) for c in changes):
        edited = edit_schedule(plan, changes, name='exchange', blocks=blocks)
        return {p.node.name:p.node.to_dict() for p in edited.blocks[len(plan.blocks):]}
    return {}


def export_schedule(plan, *, source=None, program=None, changes=(), movable=None, blocks=None) -> bytes:
    """Export all placements, including pending edits. Insertions still refer to local goal templates."""
    changes = list(changes)
    if source is None:
        source = {'plan': plan.name}
    templates = _validate(plan, source, changes, movable, blocks)
    actions = {a.name: a.to_dict() for a in plan.actions}
    insertions = []
    for change in changes:
        key = change['action_id']
        if 'insert' in change:
            insertions.append(change)
        elif key in actions:
            actions[key].update(change['patch'])
        else:
            raise PlannerError('ACTION_NOT_FOUND', 'Действие отсутствует в расписании')
    document = dict(_context(plan, program), source=source, actions=list(actions.values()),
                    insertions=insertions, movable=movable)
    if templates:
        document['block_templates'] = templates
    content = json_bytes(document)
    _size(content)
    return content


def import_schedule(plan, content: bytes, *, program=None, blocks=None) -> dict:
    """Compare with the local plan. File provenance cannot authorize reads or confer checked status."""
    _size(content)
    try:
        doc = json.loads(content.decode('utf-8'), object_pairs_hook=_unique)
        if not isinstance(doc, dict):
            raise ValueError
        source, rows = doc.pop('source'), doc.pop('actions')
        insertions, movable = doc.pop('insertions'), doc.pop('movable')
        templates = doc.pop('block_templates', {})
        if (not isinstance(rows, list) or not isinstance(insertions, list)
                or not all(isinstance(c, dict) and 'insert' in c for c in insertions)):
            raise ValueError
        json_bytes([source, insertions, movable])  # Reject non-finite numbers and lone surrogates.
        actions = {row['name']: row for row in rows}
        if len(actions) != len(rows) or actions.keys() != {a.name for a in plan.actions}:
            raise ValueError
        if json_bytes(doc) != json_bytes(_context(plan, program)):
            raise PlannerError('CALENDAR_SOURCE_INVALID', 'Мир, цели или условия расписания отличаются от выбранных')
        changes = []
        for original in plan.actions:
            row = actions[original.name]
            expected = original.to_dict()
            patch = {}
            for key in _EDITABLE:
                value = row.pop(key)
                if type(value) not in ((bool,) if key == 'locked' else (int, float)):
                    raise ValueError
                if value != expected.pop(key):
                    patch[key] = value
            if json_bytes(row) != json_bytes(expected):
                raise PlannerError('CALENDAR_SOURCE_INVALID', 'Изменены участники или параметры действия')
            if patch:
                changes.append(dict(action_id=original.name, patch=patch))
        changes.extend(insertions)
        if json_bytes(templates) != json_bytes(_validate(plan, source, changes, movable, blocks)):
            raise PlannerError('BLOCK_CONTENT_CHANGED', 'Сохранённый блок отличается от блока проекта')
        return dict(changes=changes, movable=movable)
    except PlannerError:
        raise
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as error:
        raise PlannerError('INPUT_INVALID', 'Проверьте структуру и значения файла расписания') from error
