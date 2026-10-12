"""Общие hard/soft правила L2; мягкая пригодность доступна отдельной цели L1."""

from mission_planner.domain.configuration_help import section


def entries():
    """Один контракт формулы в библиотеке, snapshot и каждом уровне PlanNode."""
    fields = {
        'kind': ('Hard: formula исключает размещения при false, precedence задаёт обязательный разрыв. Soft: formula/precedence используют явную пригодность при нарушении, suitability возвращает численную пригодность.', None),
        'goal_ids': ('Уникальные известные ID целей для formula/suitability. Для hard formula список можно опустить: тогда правило действует на все действия области. Для soft нужен явный непустой список. В PlanNode ID локальные.', None),
        'source': ('Формула получает start и duration в SI-секундах, parameters действия. В узле start относительно его начала. formula возвращает bool; ошибка вычисления не равна false. Soft suitability возвращает число в (0, 1]. Состояние L3 здесь недоступно.', None),
        'unsatisfied_suitability': ('Явная пригодность при нарушении formula/precedence: строго между 0 и 1. При выполнении равна 1. Это пользовательское предпочтение, не вероятность и не инженерная оценка риска.', '1'),
        'before': ('Локальный или глобальный ID первой цели. Hard запрещает after без before; soft пара применима только при наличии обеих целей.', None),
        'after': ('ID второй цели; разрыв считается от физического окончания первой до начала второй, в секундах без отдельного округления.', None),
        'min_gap_s': ('Неотрицательный минимальный разрыв; по умолчанию 0. Для hard обязателен, для soft задаёт предпочтение.', 's'),
        'max_gap_s': ('Необязательный максимальный разрыв, не меньше min_gap_s. Для hard это верхняя граница допустимости.', 's'),
    }
    roots = [('ConstraintSpec', 'expression'), ('ScenarioSnapshot', 'config.constraints.*.expression')]
    roots += [('PlanNode', '.'.join(['children', '*'] * level + ['constraints', '*', 'expression'])) for level in range(6)]
    return [row for owner, prefix in roots for row in section(owner=owner, scenarios=('antennaarray', 'spacecraft', 'svlbi'),
        prefix=prefix, layer='L2; soft → L1', guide='planning/HARD_CONSTRAINTS.md', fields=fields)]
