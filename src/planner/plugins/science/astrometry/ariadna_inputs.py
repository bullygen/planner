"""Explicit local files or immutable project artifacts for the native ARIADNA adapter."""

from pathlib import Path

from planner.domain import ArtifactRef
from planner.errors import PlannerError

CATALOGUES = ('VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat')


def require_ariadna(configuration):
    if not isinstance(configuration, dict) or configuration.get('engine') != 'ariadna':
        raise PlannerError('DELAY_MODEL_REQUIRED', 'Для научных задержек требуется полная внешняя ARIADNA')
    return configuration


def require_fields(configuration, *required, tropo=False):
    require_ariadna(configuration)
    files = {'file_refs'} if 'file_refs' in configuration else {'ephemeris_path', 'eop_path'}
    fields = files | {'engine', 'stations', *required}
    allowed = fields | {'block_s', 'degree', 'sample_s'}
    if tropo:
        allowed.add('tropo')
    if not fields <= configuration.keys() <= allowed or not isinstance(configuration['stations'], dict):
        raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Проверьте входные файлы, параметры модели и словарь станций ARIADNA')


def references(configuration):
    raw = configuration.get('file_refs')
    if (not isinstance(raw, dict) or set(raw) != {'ephemeris', 'eop', *CATALOGUES}
            or 'ephemeris_path' in configuration or 'eop_path' in configuration):
        raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны закреплённые JPL, EOP и три каталога внешней ARIADNA')
    result = {}
    for key, item in raw.items():
        try:
            ref = ArtifactRef.from_dict(item)
            if ref.to_dict() != item or ref.size_bytes <= 0:
                raise ValueError
        except (TypeError, KeyError, ValueError, AttributeError) as error:
            raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Нужен канонический CAS ArtifactRef', input=key) from error
        result[key] = ref
    return result


def input_paths(configuration, *, store=None, project_id=None):
    if 'file_refs' in configuration:
        refs = references(configuration)
        if store is None or project_id is None:
            raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Для ArtifactRef требуется хранилище выбранного проекта')
        try:
            return {key: store.artifact_path(project_id, ref) for key, ref in refs.items()}
        except OSError as error:
            raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Закреплённый файл ARIADNA отсутствует в проекте') from error
    eop = Path(configuration['eop_path']).expanduser().resolve()
    return {'ephemeris': Path(configuration['ephemeris_path']), 'eop': eop, **{name: eop.parent / name for name in CATALOGUES}}


def pin_files(store, project_id, *, ephemeris, eop):
    """Import files selected by a local user/operator; never interpret project-supplied host paths."""
    paths = input_paths({'ephemeris_path': ephemeris, 'eop_path': eop})
    return {key: store.put_artifact_file(project_id, path, role='project-input',
        media_type='application/octet-stream' if key == 'ephemeris' else 'text/plain').to_dict() for key, path in paths.items()}
