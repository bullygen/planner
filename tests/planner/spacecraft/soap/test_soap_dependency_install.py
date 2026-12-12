"""Установка до загрузки Files; реальный lifecycle с подставным компилятором."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from soap_adapter.lifecycle import SoapBuilder, SoapLifecycle
from soap_adapter import native_patches, regression_certificates
from soap_adapter.payload import DEFAULT_INPUT_FILES


@pytest.fixture
def installation(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'soap_dependencies', Path(__file__).resolve().parents[4] / 'scripts/planner/dependencies.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'external/spacecraft/soap'
    source.mkdir(parents=True)
    manifests = tmp_path / 'external/dependency_manifests'
    manifests.mkdir()
    contents = {'libs/cspice.a': b'pinned library', 'libs/sofa/sofa.h': b'pinned header',
                **{'Files/' + name: b'provided input' for name in DEFAULT_INPUT_FILES.values()}}
    assets = {name: {'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
              for name, data in contents.items()}
    for name, data in contents.items():
        if name.startswith('libs/'):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    # Даже небольшие upstream Files не подставляются вместо входов пользователя.
    (source / 'Files').mkdir()
    (source / 'Files/default.txt').write_text('upstream input')
    reference = {'sha256': 'reference', 'size_bytes': 1}
    lock = {'repositories': {name: {'commit': name, 'tag': 'v0.2.0', 'path': 'spacecraft/soap'}
                             for name in ('soap',)}}
    lock['repositories']['soap']['reference_inputs'] = {'test.json': reference}
    (manifests / 'sources.lock.json').write_text(json.dumps(lock))
    (manifests / 'soap-assets.lock.json').write_text(json.dumps({'assets': assets}))
    monkeypatch.setattr(module, 'REPOSITORY', tmp_path)
    monkeypatch.setattr(module, 'MANIFESTS', manifests)
    monkeypatch.setattr(module, 'SOURCE_LOCK', manifests / 'sources.lock.json')
    monkeypatch.setattr(module, 'source_state', lambda *args: {'state': 'locked'})
    monkeypatch.setattr(regression_certificates, 'reference_from_checkout', lambda *args: reference)
    monkeypatch.setattr(native_patches, 'apply_patches', lambda source: {'kind': 'fixture-build'})
    calls = []

    def compile_soap(self, source, candidate):
        calls.append('compile')
        assert (source / 'libs/cspice.a').read_bytes() == contents['libs/cspice.a']
        assert (source / 'Files').resolve() == self.data_root / 'Files'
        binary = candidate / 'build/soap'
        binary.parent.mkdir()
        binary.write_bytes(b'compiled soap')
        return binary

    def certify(self, executable, candidate, reference):
        calls.append('certify')
        assert (self.data_root / 'Files/EGM2008.dat').read_bytes()
        (candidate / 'certification').mkdir()
        (candidate / 'build/certification').mkdir()

    monkeypatch.setattr(SoapBuilder, '_compile', compile_soap)
    monkeypatch.setattr(SoapBuilder, '_certify', certify)
    runtime = tmp_path / 'code with spaces/soap_runtime'
    return module, lock, runtime, contents, calls


def upload(runtime, contents):
    for name, data in contents.items():
        if name.startswith('Files/'):
            path = runtime / 'data' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


def test_installation_and_planner_select_the_same_files_and_keep_project_inputs(installation, monkeypatch):
    import sys
    from planner.domain import ArtifactRef
    from planner.plugins.twin.spacecraft.soap_storage import catalogue_root, pin_inputs
    from planner.storage.local_project_store import ProjectStore

    module, _, runtime, _, _ = installation
    root = runtime.parent / 'data'
    store = ProjectStore(root)
    current = root / 'projects/model-inputs/models/soap'
    legacy = root / 'system/simulators/soap'
    current.mkdir(parents=True)
    (legacy / 'Files').mkdir(parents=True)
    (legacy / 'Files/orbit').write_bytes(b'old')
    chosen = []
    monkeypatch.setattr(sys, 'argv', ['dependencies.py', 'verify-assets', '--data-root', str(root)])
    monkeypatch.setattr(module, 'verify_assets', lambda runtime, data_root: chosen.append(data_root))

    for folder in (legacy, current):
        if folder == current:
            (current / 'Files').mkdir()
            (current / 'Files/orbit').write_bytes(b'new')
        module.main()
        assert chosen[-1] == catalogue_root(root) == folder
        project = store.create(folder.parent.name)
        ref = ArtifactRef.from_dict(pin_inputs(store, project.name)['orbit'])
        assert store.read_artifact(project.name, ref) == (folder / 'Files/orbit').read_bytes()

    project = store.create('private')
    tables = store.project_path(project.name) / 'models/soap/Files'
    tables.mkdir(parents=True)
    (tables / 'orbit').write_bytes(b'project')
    pinned = pin_inputs(store, project.name)
    (tables / 'orbit').write_bytes(b'changed')
    assert pin_inputs(store, project.name) == pinned
    assert store.read_artifact(project.name, ArtifactRef.from_dict(pinned['orbit'])) == b'project'

    from soap_adapter import SoapAdapter
    (legacy / 'status.json').write_text('{}')
    (legacy / 'build').mkdir()
    (legacy / 'build/soap').touch()
    monkeypatch.setattr(SoapAdapter, 'relocate', lambda **kwargs: chosen.append(kwargs))
    sys.argv[1] = 'relocate-soap'
    module.main()
    assert chosen[-1]['old_root'] == legacy and chosen[-1]['data_root'] == current


def test_build_without_inputs_then_upload_and_activate_without_recompiling(installation):
    module, lock, runtime, contents, calls = installation
    prepared = module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    assert prepared['state'] == 'AWAITING_INPUTS' and not prepared['prepared']['certified']
    assert calls == ['compile']
    assert list((runtime / 'data/Files').iterdir()) == []
    assert module.verify_assets(runtime, data_root=runtime / 'data', group='libs') == {'verified_assets': 2}
    assert SoapLifecycle(runtime).status()['active'] is None
    assert not (runtime / 'build/soap').exists()
    # Повтор установки до загрузки Files также использует готовую сборку.
    module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    assert calls == ['compile']
    upload(runtime, contents)
    ready = module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert ready['state'] == 'READY' and ready['active']['certified']
    assert ready['active']['binary_sha256'] == prepared['prepared']['binary_sha256']
    assert calls == ['compile', 'certify']
    assert not (runtime / '.prepared-build').exists()
    assert (runtime / 'source/Files/EGM2008.dat').read_bytes() == contents['Files/EGM2008.dat']
    module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'certify']


@pytest.mark.parametrize('input_data', [None, b''])
def test_inputs_checked_only_at_explicit_finalize(installation, input_data):
    module, lock, runtime, _, calls = installation
    (runtime / 'data/Files').mkdir(parents=True)
    if input_data is not None:
        (runtime / 'data/Files/EGM2008.dat').write_bytes(input_data)
    module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    if input_data is not None:
        assert (runtime / 'data/Files/EGM2008.dat').read_bytes() == input_data
    with pytest.raises(RuntimeError, match='Files/EGM2008.dat'):
        module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile']
    assert SoapLifecycle(runtime).status()['active'] is None


def test_bad_upstream_library_stops_build(installation):
    module, lock, runtime, _, calls = installation
    (module.REPOSITORY / 'external/spacecraft/soap/libs/cspice.a').write_bytes(b'changed')
    with pytest.raises(RuntimeError, match='libs/cspice.a'):
        module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    assert not calls


def test_failed_certificate_preserves_active_and_retry_reuses_binary(installation, monkeypatch):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    original = module.build_soap(lock, runtime, data_root=runtime / 'data')
    certify = SoapBuilder._certify

    def fail(self, executable, candidate, reference):
        (candidate / 'certification').mkdir()
        raise RuntimeError('certificate failed')

    monkeypatch.setattr(SoapBuilder, '_certify', fail)
    with pytest.raises(RuntimeError, match='certificate failed'):
        module.build_soap(lock, runtime, data_root=runtime / 'data', rebuild=True)
    assert SoapLifecycle(runtime).status() == original
    monkeypatch.setattr(SoapBuilder, '_certify', certify)
    # Новая сборка должна завершить сертификацию даже при прежнем active.
    module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'certify', 'compile', 'certify']
    assert SoapLifecycle(runtime).status()['previous'] == original['active']


def test_changed_pending_binary_is_rebuilt(installation):
    module, lock, runtime, contents, calls = installation
    module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    (runtime / '.prepared-build/candidate/build/soap').write_bytes(b'changed')
    upload(runtime, contents)
    module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'compile', 'certify']


def test_interrupted_build_resumes_objects_without_activating_partial_install(installation, monkeypatch):
    module, lock, runtime, _, calls = installation
    compile_soap = SoapBuilder._compile
    attempts = []
    def interrupted(self, source, candidate):
        saved = candidate / 'cmake-build/retained.o'
        attempts.append(1)
        if len(attempts) == 1:
            saved.parent.mkdir()
            saved.write_bytes(b'completed translation unit')
            raise RuntimeError('interrupted build')
        assert saved.read_bytes() == b'completed translation unit'
        return compile_soap(self, source, candidate)
    monkeypatch.setattr(SoapBuilder, '_compile', interrupted)
    with pytest.raises(RuntimeError, match='interrupted build'):
        module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    assert SoapLifecycle(runtime).status()['active'] is None
    prepared = module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    assert len(attempts) == 2 and calls == ['compile']
    assert prepared['state'] == 'AWAITING_INPUTS'


@pytest.mark.parametrize('manifest', ['sources.lock.json', 'soap-assets.lock.json'])
def test_changed_lock_invalidates_prepared_build(installation, manifest):
    module, lock, runtime, contents, calls = installation
    module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    path = module.MANIFESTS / manifest
    configuration = json.loads(path.read_text())
    configuration['revision'] = 'new declaration'
    path.write_text(json.dumps(configuration))
    upload(runtime, contents)
    module.build_soap(module.read_lock(), runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'compile', 'certify']


def test_user_inputs_need_not_match_snapshot_and_unused_inputs_are_optional(installation):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    egm = runtime / 'data/Files/EGM2008.dat'
    egm.write_bytes(b'user gravity model with different coefficients')
    # Исторический комплект содержал и другие модели, но certificates их не читают.
    manifest = module.MANIFESTS / 'soap-assets.lock.json'
    config = json.loads(manifest.read_text())
    config['assets']['Files/EGM96.dat'] = {'sha256': 'historical', 'size_bytes': 12}
    manifest.write_text(json.dumps(config))
    module.build_soap(lock, runtime, data_root=runtime / 'data', prepare_only=True)
    verified = module.verify_assets(runtime, data_root=runtime / 'data')
    assert verified['input_assets']['Files/EGM2008.dat'] == {
        'size_bytes': egm.stat().st_size, 'sha256': hashlib.sha256(egm.read_bytes()).hexdigest()}
    assert not (runtime / 'data/Files/EGM96.dat').exists()
    ready = module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert ready['active']['certification_inputs'] == verified['input_assets']
    assert calls == ['compile', 'certify']


def test_changed_input_recertifies_active_binary_without_rebuilding(installation):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    original = module.build_soap(lock, runtime, data_root=runtime / 'data')
    original_stamp = (runtime / 'build/soap').stat().st_mtime_ns
    egm = runtime / 'data/Files/EGM2008.dat'
    egm.write_bytes(b'other gravity model')
    current = module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'certify', 'certify']
    assert current['active']['certification_inputs'] != original['active']['certification_inputs']
    assert current['active']['binary_sha256'] == original['active']['binary_sha256']
    assert (runtime / 'build/soap').stat().st_mtime_ns == original_stamp
    module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'certify', 'certify']


def test_old_active_receipt_can_be_certified_without_reinstall_or_rebuild(installation):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    module.build_soap(lock, runtime, data_root=runtime / 'data')
    status_file = runtime / 'status.json'
    status = json.loads(status_file.read_text())
    del status['active']['certification_inputs']
    status_file.write_text(json.dumps(status))
    result = module.build_soap(lock, runtime, data_root=runtime / 'data')
    assert calls == ['compile', 'certify', 'certify']
    assert result['active']['certification_inputs']['Files/EGM2008.dat']


def test_input_change_during_certification_does_not_activate(installation, monkeypatch):
    module, lock, runtime, contents, _ = installation
    upload(runtime, contents)
    original = module.build_soap(lock, runtime, data_root=runtime / 'data')
    certify = SoapBuilder._certify

    def changing_input(self, *args):
        certify(self, *args)
        (runtime / 'data/Files/EGM2008.dat').write_bytes(b'changed during certification')

    monkeypatch.setattr(SoapBuilder, '_certify', changing_input)
    with pytest.raises(RuntimeError, match='Files изменились'):
        module.build_soap(lock, runtime, data_root=runtime / 'data', rebuild=True)
    assert SoapLifecycle(runtime).status() == original
