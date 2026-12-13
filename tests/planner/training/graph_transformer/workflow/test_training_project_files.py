"""Training §42: буквальные данные, потоковые refs, файловый перенос; без расчётов."""

import io
import json
import tarfile
from copy import deepcopy
from pathlib import Path

import pytest

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.domain import (
    BenchmarkRun,
    DataProduct,
    EngineProfile,
    ModelRegistryEntry,
    PipelineDefinition,
    RunManifest,
    ScenarioGeneratorConfig,
    TrainingRun,
)
from planner.plugins.training.core.storage import by_role, publish_json, read_json

from planner.plugins.training.graph_transformer.workflow.project import SaveTrainingProject

from planner.plugins.training.graph_transformer.workflow.project_files import DIRECTORIES, SaveTrainingFiles

from planner.storage.local_project_store import ProjectStore, file_digest


@pytest.fixture
def files_fixture(manifest_factory):
    original, make = manifest_factory
    dataset, _ = make()
    store = original.artifact_store
    planner = MissionPlanner(original.project, artifact_store=store, run_directory=original.run_directory,
        plugins=(ApplicationPlugin(name='test.layout', tasks=(SaveTrainingProject, SaveTrainingFiles)),))
    source = ScenarioGeneratorConfig(name='source', config={'teacher': {'restarts': 3}})
    settings = DataProduct(name='explicit-settings', format_id='lab-settings-1.0',
        data={'simulator': {'declared_fixture': 'SOAP'}, 'science': {'unit': 'V'}, 'training': {'learning_rate': .01}})
    weights = store.put_artifact(planner.project.name, b'literal-checkpoint-placeholder', role='model-weights')
    contract = publish_json(planner, 'model-contract', {'weights_sha256': weights.sha256, 'fixture': True})
    run = TrainingRun(name='training', config={'learning_rate': .01}, metrics={'fixture': 2.}, state='COMPLETE',
        artifacts=[weights, contract])
    benchmark = BenchmarkRun(name='benchmark', model_hash=contract.sha256, dataset_hash=dataset.manifest['dataset_id'],
        metrics={'fixture': 3.})
    models = [ModelRegistryEntry(name=state.lower(), state=state, contract={'fixture': True}, artifacts=[weights, contract])
              for state in ('EXPERIMENTAL', 'VALIDATED', 'PRODUCTION')]
    pipeline = PipelineDefinition(name='pipeline', profile=EngineProfile(name='fixture'),
        steps={'source': {'operation': 'inspect', 'obj': None, 'get_item': {'name': 'source'}}})
    journal = publish_json(planner, 'msb-journal', [{'operation': 'build_dataset', 'status': True}])
    generation = RunManifest(name='generation', project_fingerprint='literal', scenario_hash='literal',
        started_at='2026-01-01T00:00:00Z', state='COMPLETE', pipeline={'operation': 'build_dataset', 'obj': 'ready'},
        artifacts=[journal])
    report = DataProduct(name='report', format_id='lab-report-1.0', data={'unit': 'V', 'measured': None})
    for item in (source, settings, run, benchmark, *models, pipeline, generation, report):
        planner.project.add_item(item)
    bindings = {'ScenarioGeneratorConfig': [{'name': source.name}],
        'TeacherEngineConfig': [{'name': source.name, 'path': ['config', 'teacher']}],
        'SimulatorConfig': [{'name': settings.name, 'path': ['data', 'simulator'], 'namespace': 'soap'}],
        'L4Config': [{'name': settings.name, 'path': ['data', 'science']}],
        'TrainingConfig': [{'name': settings.name, 'path': ['data', 'training']}],
        'DatasetManifest': [{'name': dataset.name}], 'TrainingRun': [{'name': run.name}],
        'BenchmarkRun': [{'name': benchmark.name}], 'ModelRegistryEntry': [{'name': item.name} for item in models],
        'ModelArtifact': [{'name': 'experimental', 'artifact_role': 'model-weights'}],
        'PipelineDefinition': [{'name': pipeline.name}], 'RunManifest': [{'name': generation.name}],
        'Report': [{'name': report.name}]}
    composition = planner.run_task(planner.project, task='training_project', bindings=bindings)
    store.save(planner.project.name, planner.project)
    return planner, composition, dataset, bindings


def publish(planner, composition):
    return planner.run_task(composition, task='training_project_files')


def test_complete_layout_keeps_msb_root_and_uses_streamed_refs(files_fixture, monkeypatch):
    planner, composition, dataset, _ = files_fixture
    store = planner.artifact_store; root = store.project_path(planner.project.name)
    project_before = (root / 'project.json').read_bytes()
    source_before = planner.project.to_dict()
    original = store.read_artifact
    def read(project, reference):
        assert reference.role not in {'model-weights', 'instances-index', 'episodes-index', 'prefix-index', 'ranking-index'}
        return original(project, reference)
    monkeypatch.setattr(store, 'read_artifact', read)
    (root / 'tmp').rmdir()  # A transferred project can omit empty directories.
    result = publish(planner, composition)
    assert not list((root / 'tmp').iterdir())
    manifest = read_json(planner, result.artifacts['manifest'])
    assert all((root / folder).is_dir() for folder in DIRECTORIES)
    assert (root / 'project.json').read_bytes() == project_before
    assert store.open(planner.project.name).to_dict() == source_before
    for path, reference in manifest['files'].items():
        assert file_digest(root / path) == reference['sha256']
        assert (root / path).stat().st_size == reference['size_bytes']
    assert json.loads((root / result.data['manifest_path']).read_text()) == manifest
    folder = root / 'datasets' / dataset.manifest['dataset_id']
    assert json.loads((folder / 'manifest.json').read_text()) == dataset.manifest
    for role, directory in [('instances-index', 'instances'), ('episodes-index', 'episodes'),
                            ('prefix-index', 'prefix_index'), ('ranking-index', 'ranking_pairs')]:
        assert json.loads((folder / directory / 'index.ref.json').read_text()) == by_role(dataset, role).to_dict()
    assert list((root / 'configs/soap').glob('*.json'))
    assert not list((root / 'configs/simulators').glob('*.json'))
    assert len(list((root / 'configs/training').glob('*.json'))) == 1
    assert list((root / 'pipelines').glob('*.json')) and list((root / 'pipelines/requests').glob('*.json'))
    for state in ('experimental', 'validated', 'production'):
        assert len(list((root / 'models' / state).glob('*/model-weights.ref.json'))) == 1
        entry = json.loads(next((root / 'models' / state).glob('*/entry.json')).read_text())
        assert entry['state'] == state.upper()
    assert list((root / 'runs/dataset-generation').glob('*/manifest.json'))
    assert list((root / 'runs/training').glob('*/run.ref.json'))
    assert list((root / 'runs/benchmark').glob('*/run.ref.json'))
    assert list((root / 'reports').glob('*/report.ref.json'))
    assert not list((root / 'tmp').glob('training-files-*'))
    assert all(planner.project.get_item(name).to_dict() == value for name, value in source_before['items'].items() if name != 'metadata')
    from planner.domain.jobs.publications import KEY, validate_publications
    validate_publications(planner.project, previous=source_before)
    before_metadata = dict(source_before['items']['metadata'])
    after_metadata = planner.project.get_item('metadata').to_dict()
    for metadata in (before_metadata, after_metadata):
        metadata['provenance'] = {key: value for key, value in metadata['provenance'].items() if key != KEY}
    assert after_metadata == before_metadata
    assert 'training_project_files' not in planner.describe_operations()


def test_repeat_revision_and_full_bundle_preserve_files_and_empty_directories(files_fixture, tmp_path):
    planner, composition, _, bindings = files_fixture
    store = planner.artifact_store; root = store.project_path(planner.project.name)
    first = publish(planner, composition)
    files = read_json(planner, first.artifacts['manifest'])['files']
    mtimes = {path: (root / path).stat().st_mtime_ns for path in files}
    assert publish(planner, composition).to_dict() == first.to_dict()
    assert {path: (root / path).stat().st_mtime_ns for path in files} == mtimes
    source = planner.project.get_item('source').to_dict()
    source['name'] = 'source-v2'; source['config']['teacher']['restarts'] = 7
    planner.configure(planner.project, entity=source)
    updated = deepcopy(bindings)
    updated['ScenarioGeneratorConfig'][0]['name'] = updated['TeacherEngineConfig'][0]['name'] = 'source-v2'
    revision = planner.run_task(composition, task='training_project', bindings=updated)
    second = publish(planner, revision)
    assert second.data['layout_id'] != first.data['layout_id']
    assert {path: (root / path).stat().st_mtime_ns for path in files} == mtimes
    store.save(planner.project.name, planner.project)
    bundle = store.export_bundle(planner.project.name, tmp_path / 'training.tar.gz')
    copied = store.import_bundle('copy', bundle)
    copied_root = store.project_path(copied.name)
    assert all((copied_root / path).is_dir() for path in DIRECTORIES)
    assert (copied_root / 'configs/simulators').is_dir() and not list((copied_root / 'configs/simulators').iterdir())
    assert copied.get_item(second.name).to_dict() == second.to_dict()
    copy_planner = MissionPlanner(copied, plugins=planner.registry.application_plugins(), artifact_store=store,
                                  run_directory=tmp_path / 'copy-run')
    assert publish(copy_planner, copied.get_item(composition.name)).data == first.data
    assert all(file_digest(copied_root / path) == ref['sha256'] for path, ref in files.items())


@pytest.mark.parametrize('damage', ['changed', 'symlink', 'file_instead_of_directory'])
def test_existing_layout_never_overwrites_corruption_or_follows_links(files_fixture, tmp_path, damage):
    planner, composition, _, _ = files_fixture
    result = publish(planner, composition)
    root = planner.artifact_store.project_path(planner.project.name)
    path = next((root / 'configs/teachers').glob('*.json'))
    if damage == 'changed':
        path.write_text('foreign version')
    elif damage == 'symlink':
        path.unlink(); path.symlink_to(tmp_path / 'outside')
    else:
        path.unlink(); path.parent.rmdir(); path.parent.write_text('not a directory')
    before = planner.project.to_dict()
    marker = (root / result.data['manifest_path']).read_bytes()
    with pytest.raises(Exception, match='TRAINING_FILES_COLLISION|PATH_UNSAFE'):
        publish(planner, composition)
    assert planner.project.to_dict() == before
    assert (root / result.data['manifest_path']).read_bytes() == marker
    assert not (tmp_path / 'outside').exists()
    assert not list((root / 'tmp').glob('training-files-*'))


def test_corrupted_index_fails_without_reading_or_publishing_tree(files_fixture):
    planner, composition, dataset, _ = files_fixture
    root = planner.artifact_store.project_path(planner.project.name)
    ref = by_role(dataset, 'episodes-index')
    (root / ref.relative_path).write_bytes(b'x' * ref.size_bytes)
    before = planner.project.to_dict()
    with pytest.raises(Exception, match='ARTIFACT_CORRUPTED'):
        publish(planner, composition)
    assert planner.project.to_dict() == before
    assert not (root / 'configs/training_projects').exists()


def test_failed_commit_has_no_marker_and_can_resume_without_rewriting(files_fixture, monkeypatch):
    from planner.plugins.training.graph_transformer.workflow import project_files
    planner, composition, _, _ = files_fixture
    root = planner.artifact_store.project_path(planner.project.name)
    before = planner.project.to_dict()
    existing = set(root.rglob('*'))
    original = project_files.os.replace
    count = 0
    def replace(source, destination):
        nonlocal count
        relative = Path(destination).relative_to(root)
        if relative.parts[0] not in {'tmp', 'objects'}:
            count += 1
            if count == 2:
                raise OSError('fixture commit failure')
        return original(source, destination)
    monkeypatch.setattr(project_files.os, 'replace', replace)
    with pytest.raises(Exception, match='fixture commit failure'):
        publish(planner, composition)
    assert planner.project.to_dict() == before
    assert not list((root / 'configs/training_projects').glob('*.json'))
    partial = {p: p.stat().st_mtime_ns for p in root.rglob('*.json')
               if p not in existing and p.relative_to(root).parts[0] not in {'tmp', 'objects'}}
    assert partial
    monkeypatch.setattr(project_files.os, 'replace', original)
    result = publish(planner, composition)
    assert (root / result.data['manifest_path']).is_file()
    assert all(path.stat().st_mtime_ns == stamp for path, stamp in partial.items())


def test_quota_rejection_has_no_completed_tree(files_fixture):
    planner, composition, _, _ = files_fixture
    store = planner.artifact_store; root = store.project_path(planner.project.name)
    store.quota_bytes = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
    with pytest.raises(Exception, match='QUOTA_EXCEEDED'):
        publish(planner, composition)
    assert not (root / 'configs/training_projects').exists()
    assert not list((root / 'tmp').glob('training-files-*'))


@pytest.mark.parametrize('namespace', ['../escape', 'soap/sub', '/soap', 'training', 'SOAP'])
def test_simulator_namespace_is_explicit_and_cannot_redirect_paths(files_fixture, namespace):
    planner, _, _, bindings = files_fixture
    bindings['SimulatorConfig'][0]['namespace'] = namespace
    with pytest.raises(Exception, match='TRAINING_PROJECT_BINDING_INVALID'):
        planner.run_task(planner.project, task='training_project', bindings=bindings)


def test_new_simulator_namespace_needs_no_code_branch(files_fixture):
    planner, _, _, bindings = files_fixture
    bindings['SimulatorConfig'][0]['namespace'] = 'laboratory'
    composition = planner.run_task(planner.project, task='training_project', bindings=bindings)
    publish(planner, composition)
    root = planner.artifact_store.project_path(planner.project.name)
    assert list((root / 'configs/laboratory').glob('*.json'))
    assert not list((root / 'configs/soap').iterdir())


@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'escape', 'duplicate', 'file_directory_collision'])
def test_bundle_directories_do_not_admit_links_or_path_aliases(tmp_path, kind):
    store = ProjectStore(tmp_path / 'data')
    bundle = tmp_path / 'invalid.tar.gz'
    with tarfile.open(bundle, 'w:gz') as archive:
        directory = tarfile.TarInfo('../outside' if kind == 'escape' else 'directory')
        directory.type = tarfile.DIRTYPE
        if kind in {'symlink', 'hardlink'}:
            directory.type = tarfile.SYMTYPE if kind == 'symlink' else tarfile.LNKTYPE
            directory.linkname = '../outside'
        archive.addfile(directory)
        if kind == 'duplicate':
            again = tarfile.TarInfo('./directory/'); again.type = tarfile.DIRTYPE; archive.addfile(again)
        if kind == 'file_directory_collision':
            again = tarfile.TarInfo('directory'); again.size = 1; archive.addfile(again, io.BytesIO(b'x'))
    with pytest.raises(Exception, match='BUNDLE_UNSAFE|PATH_UNSAFE'):
        store.import_bundle('imported', bundle)
    assert not store.project_path('imported').exists() and not (tmp_path / 'outside').exists()


def test_quota_accounts_for_checkpoint_published_during_scan(tmp_path, monkeypatch):
    from planner.errors import PlannerError
    from planner.storage.local_project_store import ProjectStore

    store = ProjectStore(tmp_path / 'store')
    store.create('training')
    root = store.project_path('training')
    pending = root / 'runs' / '.writing-episode'
    final = pending.with_name('episode.json')
    pending.write_bytes(b'{"completed":true}')
    store.quota_bytes = sum(path.stat().st_size for path in root.rglob('*') if path.is_file())
    enumerate_paths = Path.rglob

    def publish_during_scan(directory, pattern):
        for item in list(enumerate_paths(directory, pattern)):
            if item == pending:
                pending.replace(final)
            yield item

    monkeypatch.setattr(Path, 'rglob', publish_during_scan)
    with pytest.raises(PlannerError, match='QUOTA_EXCEEDED'):
        store.check_quota(root, additional_bytes=1)
    assert final.is_file()
    store.check_quota(root, additional_bytes=0)
