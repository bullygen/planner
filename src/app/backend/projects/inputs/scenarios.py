"""Build editable scenarios from the Python programs distributed with the manual."""

import gzip
import json
from functools import lru_cache
from importlib.resources import files

from aps_app.projects.code.project_source import read_project
from aps_app.adapters.reference.book import ReferenceBook
from planner.domain import ArtifactRef, MissionProject, PipelineDefinition
from planner.errors import PlannerError

SCENARIOS = {
    'S01': ('Космическая РСДБ космос–Земля', 'S01/main.py'),
    'S02': ('Одиночный космический телескоп', 'S02/main.py'),
    'S03': ('Наземная РСДБ и ПВЗ', 'S03/main.py'),
    'S04': ('Солнечный мониторинг', 'S04/main.py'),
    'S05': ('Группировка аппаратов', 'S05/main.py'),
    'S06': ('Графовый Transformer', 'S06/main.py'),
    'S07': ('Перенос Decision Transformer', 'S07/main.py'),
    'S08': ('Форма солнечного экрана', 'S08/main.py'),
    'S09': ('РСДБ космос–космос', 'S09/main.py'),
}


# Component collections share the tutorial and its approved files. Only the offline builder runs variants.py.
VARIANTS = {
    'S05-three': ('Группировка аппаратов, три цикла записи и доставки', {'rounds': 3}),
    'S09-separate': ('РСДБ, раздельные станции наблюдения и приёма', {'ground_mode': 'separate'}),
    'S09-shared': ('РСДБ, одна станция для наблюдения и приёма', {'ground_mode': 'shared'}),
}


def catalogue(*, components=False):
    entries = SCENARIOS | VARIANTS if components else SCENARIOS
    return [{'id': key, 'title': title} for key, (title, _) in sorted(entries.items())]


@lru_cache(maxsize=len(SCENARIOS))
def load(key):
    title, filename = SCENARIOS[key]
    source_id = 'tutorials/scenarios/' + filename
    book = ReferenceBook()
    entry = book.read(source_id)
    sources = {'main.py': entry['content'], 'world.py': book.content(entry['project_root'] + '/world.py')}
    parsed = read_project(sources, sources.__getitem__)
    if not parsed:
        raise PlannerError('SOURCE_INTEGRITY', 'Проверьте run_experiment в main.py', scenario=key)
    if parsed.files != sources or not parsed.manifest.get('physical_worlds'):
        raise PlannerError('SOURCE_INTEGRITY', 'Сверьте состав папки проекта с вызовами программы', scenario=key)
    from aps_app.projects.code.physical_sources import source_inputs
    items, selected = source_inputs(parsed)
    snapshot = {'project': {'name': 'experiment', 'items': items},
                'files': selected, 'source_sha256': entry['project_digest']}
    return title, snapshot, parsed.document()


@lru_cache(maxsize=len(VARIANTS))
def variant(key):
    """Optional instrument collections are separate from the nine executable projects."""
    if key not in VARIANTS:
        raise PlannerError('INPUT_INVALID', 'Выберите коллекцию приборов')
    raw = files('aps_app.projects').joinpath('component_variants', key + '.json.gz').read_bytes()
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
            raise PlannerError('INPUT_INVALID', 'Загрузите дополнительные таблицы во входные файлы проекта')
        try:
            import ariadna_data
        except ImportError as error:
            raise PlannerError('INPUT_INVALID', 'Для опыта нужна полная установка APS с ARIADNA') from error
        catalogues = ariadna_data.catalogue_directory()
        for key, value in snapshot['files'].items():
            ref = ArtifactRef.from_dict(value)
            if key == 'ephemeris':
                source = root / 'projects/model-inputs/models/ariadna/linux_p1550p2650.440t'
            else:
                source = catalogues / ('EOPC04_14_IAU2000_62-now.cat' if key == 'eop' else key)
            if not source.is_file():
                raise PlannerError('INPUT_INVALID', 'Для опыта нужен установленный файл ARIADNA', file=source.name)
            inputs.append((source, ref))
    return inputs


def populate(store, project, snapshot, program, inputs):
    """Use only statically parsed objects and approved scientific data paths."""
    for path, ref in inputs:
        store.put_artifact_file(project.name, path, role=ref.role, media_type=ref.media_type, expected_reference=ref)
    for item in MissionProject.from_dict(snapshot['project']).get_items():
        project.add_item(item)
    project.add_item(PipelineDefinition.from_dict(program['entity']))
