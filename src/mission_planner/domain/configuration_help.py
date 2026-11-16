"""Общий формат контекстной справки; описания полей предоставляют сценарии."""
from copy import deepcopy

def section(owner, prefix, *, scenarios=(), formats=(), layer, guide, fields):
    """Развернуть описания соседних полей, сохранив явную область применимости."""
    rows = []
    for key, (description, unit) in fields.items():
        path = (prefix + "." + key).strip(".")
        rows.append({"owner": owner, "path": path.split(".") if path else [],
                     "scenarios": list(scenarios), "formats": list(formats), "layer": layer, "guide": guide,
                     "description": description, "unit": unit})
    return rows



def configuration_help(plugins=None):
    """Собрать только metadata установленных расширений, без исполнения их моделей."""
    from mission_planner.app.extensions import installed_plugins
    plugins = installed_plugins() if plugins is None else plugins
    entries = [row for plugin in plugins if plugin.configuration_entries is not None
               for row in plugin.configuration_entries()]
    entries += section(owner='operation:run_task', prefix='', layer='L1–L4', guide='architecture/EXTENSIONS.md',
        fields={'task': ('Имя установленного шага сценария. Остальные аргументы описаны в справке выбранного шага.', None)})
    for operation in ('run_pipeline', 'run_training_pipeline'):
        entries += section(owner='operation:' + operation, prefix='', layer='MSB', guide='architecture/API.md',
            fields={'bindings': ('Имена входов графа и соответствующие им объекты проекта. В шагах вход выбирается ссылкой @имя.', None)})
    entries += section(owner='PipelineDefinition', prefix='steps.*', layer='MSB', guide='architecture/API.md', fields={
        'operation': ('Имя публичной операции из каталога. Шаг выполняется средствами MSB; произвольный Python код здесь не задаётся.', None),
        'obj': ('Вход операции либо @имя_шага для ссылки на предыдущий результат. Для выбора сохранённого объекта по имени используйте шаг inspect/get_item. null оставляет выбор входа контексту pipeline.', None),
        'method': ('Необязательное имя конкретного метода операции; без него используется обычная диспетчеризация MSB.', None),
        'after': ('Имя либо список имён шагов, которые должны завершиться прежде этого шага. Зависимость не подменяет obj результатом указанного шага.', None),
        'attributes': ('Аргументы операции отдельным JSON объектом. Прямое поле шага с тем же именем перекрывает вложенный аргумент целиком; вложенные словари автоматически не объединяются.', None),
    })
    identities = [(row['owner'], tuple(row['path']), tuple(row['scenarios']), tuple(row.get('formats', ()))) for row in entries]
    if len(identities) != len(set(identities)):
        raise ValueError('Повтор пути контекстной справки')
    return {'schema_version': 'configuration-help-1.0', 'entries': deepcopy(entries)}
