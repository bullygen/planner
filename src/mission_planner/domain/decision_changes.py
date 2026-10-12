"""Общий L1→L2 журнал изменений семантических решений, без скалярной нормы.

Не содержит физики прибора. Сравниваются объявленные решения, цели и начала
блоков. Конфигурация сравнивается только по путям переменных L1: телеметрия
и служебные поля, добавленные симулятором, решениями пользователя не являются.
"""

from copy import deepcopy

from mission_planner.domain.plans import schedule_hash

_MISSING = object()


def _path(value, path):
    """Прочитать существующий JSON путь, отличая отсутствие от явного null."""
    try:
        for part in path:
            value = value[part]
        return value
    except (KeyError, IndexError, TypeError):
        return _MISSING


def decision_changes(intent, schedule):
    """Сохранить отдельные изменённые значения; равные поля не копируются.

Это сравнение запрошенного и полученного кандидата L2. Статус исполнения
L3 хранится отдельно в PlanEvaluation. Несколько действий одной цели
сохраняются списком, а не сводятся к произвольно выбранному последнему.
"""
    entries = []
    compared = 0

    def compare(path, before, after, *, unit=None, action_ids=None):
        nonlocal compared
        if isinstance(before, dict) and isinstance(after, dict):
            for key in sorted(before.keys() | after.keys()):
                compare([*path, key], before.get(key, _MISSING), after.get(key, _MISSING), unit=unit, action_ids=action_ids)
            return
        compared += 1
        if before is _MISSING and after is _MISSING:
            return
        if before is not _MISSING and after is not _MISSING and before == after and isinstance(before, bool) == isinstance(after, bool):
            return
        entries.append({'path': path, 'before_present': before is not _MISSING,
                        'after_present': after is not _MISSING,
                        'before': None if before is _MISSING else deepcopy(before),
                        'after': None if after is _MISSING else deepcopy(after),
                        'change': 'added' if before is _MISSING else 'removed' if after is _MISSING else 'changed',
                        'unit': unit, 'action_ids': list(action_ids or [])})

    actions = {}
    for action in schedule.actions:
        actions.setdefault(action.goal_id, []).append(action)
    blocks = {block.name: block for block in schedule.blocks}
    # Не выдаём скопированный repaired_decisions за фактическое размещение.
    for key in sorted(intent.decisions.keys() | schedule.repaired_decisions.keys()):
        before = intent.decisions.get(key, _MISSING)
        if key in {'preferred_starts_s', 'block_starts_s'} and isinstance(before, dict):
            for identifier, value in sorted(before.items()):
                members = actions.get(identifier, [])
                realized = ([a.start_s for a in members] if len(members) > 1 else
                            members[0].start_s if members else _MISSING) if key == 'preferred_starts_s' else (
                            blocks[identifier].start_s if identifier in blocks else _MISSING)
                compare(['decisions', key, identifier], value, realized, unit='s',
                        action_ids=[a.name for a in members] if key == 'preferred_starts_s' else [])
        elif key not in {'preferred_starts_s', 'block_starts_s'}:
            compare(['decisions', key], before, schedule.repaired_decisions.get(key, _MISSING))
    for goal in intent.goals.get_items():
        members = actions.get(goal.name, [])
        # Параметры остаются непрозрачным контрактом плагина: сравниваются
        # значения, без знания прибора, физических ключей или единиц.
        for field in ('duration_s', 'target_id', 'resources', 'parameters'):
            after = ([getattr(a, field) for a in members] if len(members) > 1 else
                     getattr(members[0], field) if members else _MISSING)
            compare(['goals', goal.name, field], getattr(goal, field), after,
                    unit='s' if field == 'duration_s' else None, action_ids=[a.name for a in members])
    for block in intent.blocks:
        if block.name not in intent.decisions.get('block_starts_s', {}):
            compare(['blocks', block.name, 'start_s'], block.start_s,
                    blocks[block.name].start_s if block.name in blocks else _MISSING, unit='s')
    for spec in intent.provenance.get('decision_variables', []):
        if spec['kind'] == 'config':
            path = spec['path']
            compare(['scenario', 'config', *path], _path(intent.scenario.config, path),
                    _path(schedule.scenario.config, path))
    return {'schema': 'decision-changes-1.0', 'intent_ref': intent.name,
            'schedule_hash': schedule_hash(schedule), 'schedule_status': schedule.status,
            'scope': 'requested_semantic_decisions_to_final_l2_candidate',
            'compared_fields': compared, 'entries': entries}
