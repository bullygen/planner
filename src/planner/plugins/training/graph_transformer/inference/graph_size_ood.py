"""Training §37: наблюдавшиеся размеры validation-графов и формальный OOD.

Минимум и максимум относятся к уникальным входам сохранённых validation
episodes, отдельно для каждого сценария. Это область проверенных размеров,
не оценка вероятности отказа и не статистическая модель необычности масок.
Память накопителя зависит от числа сценариев, а не от числа входных графов.
"""

from copy import deepcopy

from planner.errors import PlannerError

SCHEMA = 'validation-graph-size-1.0'
FIELDS = ('nodes', 'edges', 'goals')


def graph_size(graph):
    """Посчитать сохранённые строки без копирования признаков и тензоров."""
    try:
        if any(not isinstance(graph[key], list) for key in ('node_features', 'edge_features', 'goal_ids')):
            raise ValueError('JSON arrays required')
        values = {name: len(graph[key]) for name, key in
                  (('nodes', 'node_features'), ('edges', 'edge_features'), ('goals', 'goal_ids'))}
        if values['nodes'] < 1 or values['goals'] > values['nodes']:
            raise ValueError('graph counts')
        return values
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError('TRAINING_GRAPH_SIZE_INVALID', 'Нужны узлы, рёбра и цели сохранённого графа') from error


def empty_ranges():
    """Пустой validation split не создаёт диапазон из train или test."""
    return {'schema': SCHEMA, 'split': 'validation', 'by_scenario': {}}


def add_graph(ranges, graph):
    """Добавить один уникальный validation instance; дедупликация выполняется SQLite."""
    sizes = graph_size(graph)
    scenario = graph.get('scenario')
    if not isinstance(scenario, str) or not scenario:
        raise PlannerError('TRAINING_GRAPH_SIZE_INVALID', 'Нужно имя сценария validation-графа')
    entry = ranges['by_scenario'].setdefault(scenario, {'instance_count': 0,
        **{name: {'minimum': size, 'maximum': size} for name, size in sizes.items()}})
    entry['instance_count'] += 1
    for name, size in sizes.items():
        entry[name]['minimum'] = min(entry[name]['minimum'], size)
        entry[name]['maximum'] = max(entry[name]['maximum'], size)


def validate_ranges(value, *, error_code='0698_MODEL_CONTRACT_INVALID', maximum_instances=None):
    """Проверить целые границы; отсутствие старой записи не заменять нулём."""
    if value is None:
        return
    valid = (isinstance(value, dict) and set(value) == {'schema', 'split', 'by_scenario'}
             and value.get('schema') == SCHEMA and value.get('split') == 'validation'
             and isinstance(value.get('by_scenario'), dict))
    total = 0
    if valid:
        for scenario, entry in value['by_scenario'].items():
            valid = (isinstance(scenario, str) and bool(scenario) and isinstance(entry, dict)
                     and set(entry) == {'instance_count', *FIELDS}
                     and type(entry.get('instance_count')) is int and entry['instance_count'] > 0)
            if not valid:
                break
            total += entry['instance_count']
            for field in FIELDS:
                bounds = entry[field]
                valid = (isinstance(bounds, dict) and set(bounds) == {'minimum', 'maximum'}
                         and all(type(bounds[key]) is int for key in ('minimum', 'maximum'))
                         and (1 if field == 'nodes' else 0) <= bounds['minimum'] <= bounds['maximum'])
                if not valid:
                    break
            if (not valid or entry['goals']['maximum'] > entry['nodes']['maximum']
                    or entry['goals']['minimum'] > entry['nodes']['minimum']
                    or entry['instance_count'] == 1 and any(entry[name]['minimum'] != entry[name]['maximum'] for name in FIELDS)):
                valid = False
                break
    if not valid or maximum_instances is not None and total > maximum_instances:
        raise PlannerError(error_code, 'Некорректные диапазоны размеров validation-графов')


def assess_graph_size(graph, reference):
    """Точные включительные границы; нет произвольного tolerance или train fallback."""
    validate_ranges(reference)
    entry = reference['by_scenario'].get(graph['scenario']) if reference is not None else None
    try:
        sizes = graph_size(graph)
    except PlannerError:
        return {'status': 'invalid_graph', 'reasons': ['0480_GRAPH_SIZE_INVALID'], 'observed': None, 'reference': None}
    if entry is None:
        return {'status': 'reference_missing', 'reasons': ['1619_VALIDATION_GRAPH_SIZE_MISSING'],
                'observed': sizes, 'reference': None}
    reasons = [name.upper() + '_COUNT_OUTSIDE_VALIDATION' for name in FIELDS
               if not entry[name]['minimum'] <= sizes[name] <= entry[name]['maximum']]
    return {'status': 'outside_validation_range' if reasons else 'within_validation_range',
            'reasons': reasons, 'observed': sizes, 'reference': deepcopy(entry)}
