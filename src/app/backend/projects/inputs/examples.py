"""Build editable examples from the Python programs distributed with the manual."""

import gzip
import json
from functools import lru_cache
from importlib.resources import files

from aps_app.projects.code.project_source import read_project
from aps_app.adapters.reference.book import ReferenceBook
from planner.domain import ArtifactRef, MissionProject, PipelineDefinition
from planner.errors import PlannerError

_book = ReferenceBook()
EXAMPLES = {folder.rsplit('/', 1)[-1]: (_book.entries[folder + '/main.py']['title'], folder.rsplit('/', 1)[-1] + '/main.py')
            for folder in (_book.manifest or {}).get('projects', {})}
VARIANTS = {p.name.removesuffix('.json.gz'): p for p in files('aps_app.projects').joinpath('component_variants').iterdir()
            if p.name.endswith('.json.gz')}


def catalogue(*, components=False):
    titles = {key: title for key, (title, _) in EXAMPLES.items()}
    if components:
        titles.update((key, variant(key)['name']) for key in VARIANTS)
    return [{'id': key, 'title': title} for key, title in sorted(titles.items())]


@lru_cache(maxsize=len(EXAMPLES))
def load(key):
    title, filename = EXAMPLES[key]
    source_id = 'tutorials/scenarios/' + filename
    entry = _book.read(source_id)
    sources = {'main.py': entry['content'], 'world.py': _book.content(entry['project_root'] + '/world.py')}
    parsed = read_project(sources, sources.__getitem__)
    if not parsed:
        raise PlannerError('SOURCE_INTEGRITY', 'Проверьте run_experiment в main.py', example=key)
    if parsed.files != sources or not parsed.manifest.get('physical_worlds'):
        raise PlannerError('SOURCE_INTEGRITY', 'Сверьте состав папки проекта с вызовами программы', example=key)
    from aps_app.projects.code.physical_sources import source_inputs
    items, selected = source_inputs(parsed)
    snapshot = {'project': {'name': 'experiment', 'items': items},
                'files': selected, 'source_sha256': entry['project_digest']}
    return title, snapshot, parsed.document()


@lru_cache(maxsize=len(VARIANTS))
def variant(key):
    """Optional instrument collections are separate from the nine executable projects."""
    if key not in VARIANTS:
        raise PlannerError('INPUT_COLLECTION_UNKNOWN', 'Выберите коллекцию приборов')
    raw = VARIANTS[key].read_bytes()
    return json.loads(gzip.decompress(raw))


def installed_files(choices):
    """Only allow catalogues from the installation. Never resolve a filename from user Python."""
    from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
    # Pin only well-known table roles. ProjectStore verifies the entire
    # reference, including its hash, before accepting any bytes.
    return {key: choices[key] for key in ('ephemeris', 'eop', *CATALOGUES) if key in choices}


def input_files(root, snapshot):
    """Resolve the installation inputs before reserving a new project."""
    inputs = []
    if snapshot['files']:
        if installed_files(snapshot['files']) != snapshot['files']:
            raise PlannerError('INPUT_UPLOAD_REQUIRED', 'Загрузите дополнительные таблицы во входные файлы проекта')
        try:
            import ariadna_data
        except ImportError as error:
            raise PlannerError('ARIADNA_INSTALLATION_REQUIRED', 'Для опыта нужна полная установка APS с ARIADNA') from error
        catalogues = ariadna_data.catalogue_directory()
        for key, value in snapshot['files'].items():
            ref = ArtifactRef.from_dict(value)
            if key == 'ephemeris':
                source = root / 'projects/model-inputs/models/ariadna/linux_p1550p2650.440t'
            else:
                source = catalogues / ('EOPC04_14_IAU2000_62-now.cat' if key == 'eop' else key)
            if not source.is_file():
                raise PlannerError('ARIADNA_INPUT_MISSING', 'Для опыта нужен установленный файл ARIADNA', file=source.name)
            inputs.append((source, ref))
    return inputs


def populate(store, project, snapshot, program, inputs):
    """Use only statically parsed objects and approved scientific data paths."""
    for path, ref in inputs:
        store.put_artifact_file(project.name, path, role=ref.role, media_type=ref.media_type, expected_reference=ref)
    for item in MissionProject.from_dict(snapshot['project']).get_items():
        project.add_item(item)
    project.add_item(PipelineDefinition.from_dict(program['entity']))
