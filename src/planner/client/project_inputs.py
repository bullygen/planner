"""Portable, named versions of authored inputs shared by a Python project and the board."""
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

from planner.domain import DataProduct, ExperimentIntent
from planner.errors import PlannerError


def version_changes(before, after, path=()):
    """Compare native serialized configuration. Rows are addressed within one immutable base."""
    if type(before) is type(after):
        if isinstance(before, dict) and before.keys() == after.keys():
            return [change for key in before for change in version_changes(before[key], after[key], (*path, key))]
        if isinstance(before, list) and len(before) == len(after):
            return [change for i, (old, new) in enumerate(zip(before, after))
                    for change in version_changes(old, new, (*path, i))]
        if before == after:
            return []
    return [[list(path), deepcopy(after)]]


def version_data(spec, get):
    if 'snapshot' in spec:
        return spec['snapshot']
    item = get(spec['base'])
    if item is None:
        raise PlannerError('SOURCE_INPUT_MISSING', 'Отсутствует базовая версия физического входа', object_name=spec['base'])
    data = item.to_dict()
    try:
        for path, value in spec['changes']:
            owner = data
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = deepcopy(value)
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise PlannerError('SOURCE_INPUT_INVALID', 'Путь изменения отсутствует в исходной конфигурации') from error
    return data


def apply_input_versions(project, versions):
    """Restore explicit input snapshots into a freshly built MissionProject."""
    types = {cls.__name__: cls for cls in (ExperimentIntent, DataProduct)}
    for name, spec in versions.items():
        data = version_data(spec, project.get_item)
        if data.get('type') not in types or name != data.get('name'):
            raise PlannerError('SOURCE_INPUT_INVALID', 'Нужна именованная конфигурация мира или модели')
        item = types[data['type']].from_dict(data)
        previous = project.get_item(name)
        if previous is None:
            project.add_item(item)
        elif previous.to_dict() != item.to_dict():
            raise PlannerError('SOURCE_INPUT_CONFLICT', 'Версия с этим именем имеет другое содержание', object_name=name)
    return project


def preparation_context():
    """Opt in to input preparation; ordinary program arguments also work inside a RunScript."""
    if sys.argv[1:2] != ['--prepare-inputs']:
        return None
    path = os.environ.get('APS_SCRIPT_CONTEXT')
    if not path:
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Подготовка требует контекста задания и объявленного JSON-выхода project')
    context = json.loads(Path(path).read_text(encoding='utf-8'))
    if 'project' not in context['outputs'] or len(context['argv']) > 2:
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Укажите выход project и не более одного JSON-словаря параметров')
    return context


def write_prepared_inputs(project, context, bindings):
    """Write a RunScript preparation result containing configurations and portable references."""
    items = [item.to_dict() for item in project.get_items() if item.name != 'metadata']
    output = {'format_id': 'aps-prepared-configurations-1.0', 'entities': items, 'bindings': bindings}
    Path(context['outputs']['project']).write_text(json.dumps(output, ensure_ascii=False, allow_nan=False), encoding='utf-8')
