"""Named scientific files used by a world and its bound models."""
from copy import deepcopy

from planner.errors import PlannerError


_TITLES = {
    'eop': 'Ориентация Земли (C04)',
    'ephemeris': 'Эфемериды Солнечной системы (JPL)',
    'VLBI_ocload_40.cat': 'Океаническая нагрузка станций',
    'VLBI_atmload4_12.cat': 'Атмосферная нагрузка станций',
    'antenna-info.cat': 'Каталог антенн',
}


def _tables(world, models):
    joint = world['data'].get('joint_science', {})
    configurations = [(world['name'], joint.get('config') if isinstance(joint, dict) else None)]
    owners = dict.fromkeys(binding['input_ref'] for binding in world['data'].get('model_bindings', [])
                           if isinstance(binding, dict) and isinstance(binding.get('input_ref'), str))
    for name in owners:
        model = models.get(name)
        scene = model.get('snapshot') if isinstance(model, dict) else None
        config = scene.get('config') if isinstance(scene, dict) else None
        if isinstance(config, dict):
            configurations.append((name, config.get('science')))
    for owner, science in configurations:
        delay = science.get('delay_model') if isinstance(science, dict) else None
        if isinstance(delay, dict) and isinstance(delay.get('file_refs'), dict):
            yield owner, delay['file_refs']


def file_roles(world, models, *, registered_files=None):
    """Describe each table's owner, physical role and selected project filename."""
    catalogue = registered_files or {}
    return [
        {'owner': owner, 'role': role, 'title': _TITLES.get(role, role),
         'filename': next((name for name, known in catalogue.items() if known == ref), None)}
        for owner, refs in _tables(world, models) for role, ref in refs.items()
        if isinstance(ref, dict) and ref.get('type') == 'ArtifactRef'
    ]


def selected_files(world, models, catalogue):
    """Return the registered files used by the current world and its instruments."""
    if not catalogue:
        return {}
    return {row['filename']: catalogue[row['filename']]
            for row in file_roles(world, models, registered_files=catalogue) if row['filename'] is not None}


def input_file(catalogue, name):
    """Return a private copy of a registered file reference."""
    ref = catalogue.get(name) if isinstance(name, str) else None
    if not isinstance(ref, dict) or ref.get('type') != 'ArtifactRef':
        raise PlannerError('WORLD_INPUT_FILE_INVALID', 'Укажите полное имя, которое однозначно выбирает файл проекта', file=name)
    return deepcopy(ref)


def select_file(world, models, *, owner, role, name, registered_files):
    """Replace one table by a registered file. Return the world and only changed model inputs."""
    selected = input_file(registered_files, name)
    changed_world = deepcopy(world)
    changed_models = {owner: deepcopy(models[owner])} if owner in models else {}
    for table_owner, refs in _tables(changed_world, changed_models):
        if owner == table_owner and role in refs and isinstance(refs[role], dict):
            if refs[role] == selected:
                return {'world': changed_world, 'models': {}}
            refs[role] = selected
            return {'world': changed_world, 'models': changed_models}
    raise PlannerError('WORLD_INPUT_FILE_INVALID', 'Выберите назначение таблицы физического мира')

def world_headers(inputs, *, compact=False):
    """Use short forms only for exact, reproducible project file and goal declarations."""
    from planner.plugins.scheduler.spacecraft.goal_references import GOAL_REFERENCE_PARAMETERS, goal_reference_fields
    from msb_arch import ValidationError
    from planner.storage.local_project_store import artifact_reference

    result = dict(inputs)
    if 'input_files' in inputs:
        if not isinstance(inputs['input_files'], dict):
            raise PlannerError('WORLD_INPUT_FILE_INVALID', 'Задайте входные файлы по именам')
        files = result['input_files'] = dict(inputs['input_files'])
        keys = ('sha256', 'size_bytes', 'media_type')
        for name, ref in files.items():
            if not isinstance(ref, dict) or not ref.keys() >= set(keys):
                continue
            short = {k:ref[k] for k in keys}
            if compact and ref.get('role') == 'project-input' or not compact and len(ref) == len(keys):
                try:
                    full = artifact_reference(**short, role='project-input').to_dict()
                except (TypeError, ValueError, ValidationError) as error:
                    raise PlannerError('WORLD_INPUT_FILE_INVALID', 'Проверьте хеш, размер и тип файла', file=name) from error
                if not compact or full == ref:
                    files[name] = short if compact else full
    if 'model_headers' in inputs:
        if not isinstance(inputs['model_headers'], dict):
            raise PlannerError('WORLD_MODEL_HEADER_INVALID', 'Задайте описания моделей по именам')
        headers = result['model_headers'] = dict(inputs['model_headers'])
        for name, header in headers.items():
            if not isinstance(header, dict) or not isinstance(header.get('snapshot', {}), dict):
                raise PlannerError('WORLD_MODEL_HEADER_INVALID', 'Задайте описание модели словарём', model=name)
            snapshot = header.get('snapshot', {})
            fields = snapshot.get('goal_reference_fields')
            if compact and fields:
                fields = next((k for k in GOAL_REFERENCE_PARAMETERS if goal_reference_fields(k) == fields), fields)
            elif not compact and isinstance(fields, str):
                if fields not in GOAL_REFERENCE_PARAMETERS:
                    raise PlannerError('WORLD_GOAL_SCHEMA_UNKNOWN', 'Укажите известную схему ссылок или имена полей целей')
                fields = goal_reference_fields(fields)
            else:
                continue
            headers[name] = {**header, 'snapshot': {**snapshot, 'goal_reference_fields': fields}}
    return result
