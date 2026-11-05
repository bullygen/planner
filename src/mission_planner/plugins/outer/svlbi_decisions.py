"""L1 КРСДБ §2: общие t_on и t_off научных сканов одного batch.

Работает через подключаемый DecisionCodec. MSB/domain не содержат названий
этих переменных. Проверку времени, ресурсов и динамики выполняют L2–L4;
пауза не служит оценкой длительности неизвестного перенаведения.
"""

import math

from mission_planner.errors import PlannerError

KINDS = {'svlbi_scan_duration', 'svlbi_gap_duration'}


def batch_members(context, spec, *, allow_single_gap=False):
    """Найти всю группу по первому научному goal, сохраняя порядок scan_index."""
    anchor = spec.get('goal_id')
    if (context.scenario.scenario != 'svlbi' or not isinstance(anchor, str) or not anchor
            or 'goal_ids' in spec):
        raise PlannerError('DECISION_INVALID', 'Переменная batch требует svlbi и goal_id первого science scan')
    members = [g for g in context.goals.get_items() if g.parameters.get('batch_anchor_goal_id') == anchor]
    scans = [g for g in members if g.kind == 'science_scan']
    if not scans or any(type(g.parameters.get('scan_index')) is not int for g in scans):
        raise PlannerError('DECISION_INVALID', 'В batch нужны научные сканы с целыми scan_index')
    scans.sort(key=lambda g: g.parameters['scan_index'])
    if scans[0].name != anchor or [g.parameters['scan_index'] for g in scans] != list(range(len(scans))):
        raise PlannerError('DECISION_INVALID', 'Нужен полный batch с последовательными scan_index от нуля')
    if spec['kind'] == 'svlbi_gap_duration' and len(scans) < 2 and not allow_single_gap:
        raise PlannerError('DECISION_INVALID', 'Для паузы нужны хотя бы два научных скана')
    return members, scans


def require_unprotected(intent, members):
    """Запретить изменение batch внутри frozen/reference блока или прошлого."""
    affected = {g.name for g in members}
    config = intent.scenario.config
    protected = {a['goal_id'] for a in config.get('locked_actions', [])}
    protected.update(goal for block in intent.blocks for goal in block.goal_map.values())
    if intent.initial_schedule is not None:
        protected.update(a.goal_id for a in intent.initial_schedule.actions
                         if a.locked or a.start_s < config.get('past_until_s', 0.))
    if affected & protected:
        raise PlannerError('LOCKED_PLAN', 'Сначала раскройте защищённый batch; прошлое изменять нельзя')


class SvlbiBatchTiming:
    """Экспозиция меняет всю группу; пауза задаёт точный hard end-to-start gap."""

    IMPLEMENTATION_FILES = {'sequence': '../../scenarios/svlbi_sequence.py',
                            'precedence': '../../domain/precedence.py'}

    def validate(self, intent, variables):
        """Один параметр batch имеет одного владельца; bounds проверяются до поиска."""
        seen, duration_goals = set(), set()
        for spec in variables:
            if spec['kind'] not in KINDS:
                continue
            members, scans = batch_members(intent, spec)
            require_unprotected(intent, members)
            key = (spec['kind'], spec['goal_id'])
            bounds = spec.get('bounds')
            minimum, maximum = (10., 300.) if spec['kind'] == 'svlbi_scan_duration' else (0., math.inf)
            if (key in seen or spec.get('type', 'float') not in ('float', 'int')
                    or not isinstance(bounds, list) or len(bounds) != 2
                    or any(type(x) not in (int, float) or not math.isfinite(x) for x in bounds)
                    or not minimum <= bounds[0] < bounds[1] <= maximum
                    or spec.get('type') == 'int' and any(x != round(x) for x in bounds)):
                raise PlannerError('DECISION_INVALID', 'Нужны неповторяющиеся переменные и конечные допустимые bounds в секундах')
            if spec['kind'] == 'svlbi_gap_duration':
                approval = spec.get('approval_state', 'draft')
                if approval not in ('draft', 'reviewed', 'released'):
                    raise PlannerError('DECISION_INVALID', 'Неизвестный approval_state для ограничения паузы')
                if not intent.scenario.sandbox and approval != 'released':
                    raise PlannerError('CONSTRAINT_UNRELEASED', 'Production требует released для диапазона паузы batch')
            seen.add(key)
            if spec['kind'] == 'svlbi_scan_duration':
                duration_goals.update(g.name for g in scans)
        if any(v['kind'] == 'duration' and v.get('goal_id') in duration_goals for v in variables):
            raise PlannerError('DECISION_INVALID', 'Одиночная duration конфликтует с общей экспозицией batch')

    def apply(self, intent, spec, value):
        """Менять копию intent, не окна/эпоху/параметры физики и не экспозицию калибратора."""
        self.validate(intent, [spec])
        if type(value) not in (int, float) or not math.isfinite(value) or not spec['bounds'][0] <= value <= spec['bounds'][1]:
            raise PlannerError('DECISION_INVALID', 'Время batch должно лежать в объявленных bounds')
        _, scans = batch_members(intent, spec)
        if spec['kind'] == 'svlbi_scan_duration':
            for goal in scans:
                goal.duration_s = value
            return
        # t_off включает всё между научными экспозициями, в том числе service,
        # калибровку и оба возможных slew. Недостаточная пауза даёт INFEASIBLE.
        pairs = {(a.name, b.name) for a, b in zip(scans, scans[1:])}
        rules = [rule for rule in intent.scenario.config.get('constraints', [])
                 if not (rule.get('generated_svlbi_gap') is True and
                         (rule.get('expression', {}).get('before'), rule.get('expression', {}).get('after')) in pairs)]
        for before, after in zip(scans, scans[1:]):
            rules.append({'name': f'svlbi-gap-{after.name}', 'kind': 'hard', 'owner': 'scenario',
                'approval_state': spec.get('approval_state', 'draft'), 'generated_svlbi_gap': True,
                'units': {'min_gap_s': 's', 'max_gap_s': 's'}, 'evidence_refs': ['vision_svlbi:2'],
                'expression': {'kind': 'precedence', 'before': before.name, 'after': after.name,
                               'min_gap_s': value, 'max_gap_s': value}})
        intent.scenario.config['constraints'] = rules

    def repaired(self, spec, evaluation, requested):
        """Вернуть фактическое единое значение; неполный/разнородный phenotype отклоняется."""
        _, scans = batch_members(evaluation.schedule, spec, allow_single_gap=True)
        names = {g.name for g in scans}
        selected = [a for a in evaluation.schedule.actions if a.goal_id in names]
        actions = {a.goal_id: a for a in selected}
        if len(selected) != len(scans) or set(actions) != names:
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил полный batch')
        ordered = [actions[g.name] for g in scans]
        if spec['kind'] == 'svlbi_gap_duration' and len(ordered) == 1:
            return requested  # Applicability is explicitly INACTIVE in the decoded decision record.
        values = ([a.duration_s for a in ordered] if spec['kind'] == 'svlbi_scan_duration' else
                  [b.start_s - a.get_end_s() for a, b in zip(ordered, ordered[1:])])
        if (any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
                or any(not math.isclose(v, values[0], abs_tol=1e-8, rel_tol=0) for v in values)):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил единое время batch')
        return values[0]

    def activity(self, intent, spec):
        _, scans = batch_members(intent, spec, allow_single_gap=True)
        if spec['kind'] == 'svlbi_gap_duration' and len(scans) < 2:
            return {'status': 'INACTIVE', 'reason': 'В выбранном batch один скан; межсканового интервала нет'}
        return {'status': 'ACTIVE'}
