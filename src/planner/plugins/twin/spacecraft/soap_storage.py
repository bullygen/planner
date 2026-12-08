"""Pinned project files for the public SoapSimulator(data_root=...) interface."""
import json
import os
import fcntl
from pathlib import Path
import shutil

from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.storage.layout import default_root
from planner.storage.local_project_store import atomic_json, safe_path


def catalogue_root(root=None):
    root = Path(root) if root is not None else default_root()
    current = root/'projects/model-inputs/models/soap'
    legacy = root/'system/simulators/soap'
    return legacy if (legacy/'Files').is_dir() and not (current/'Files').is_dir() else current


def recorded_inputs(store, project_id):
    if store is not None and project_id:
        path = safe_path(store.project_path(project_id), 'models/soap/inputs.json')
        if path.is_file():
            return json.loads(path.read_bytes())
    return None


def record_inputs(store, project_id, refs):
    if refs:
        atomic_json(safe_path(store.project_path(project_id), 'models/soap/inputs.json'), refs)


def pin_inputs(store, project_id):
    """Copy the selected installation tables into the project's immutable CAS once."""
    with store.lock(project_id):
        stored = recorded_inputs(store, project_id)
        if stored is not None:
            return stored
        source = safe_path(store.project_path(project_id), 'models/soap/Files')
        if not source.is_dir():
            source = catalogue_root(store.root)/'Files'
        if not source.is_dir():
            return {}
        refs = {}
        for file in sorted(source.iterdir()):
            if not file.is_file() or file.is_symlink():
                raise PlannerError('SOAP_INPUT_INVALID', 'Нужны обычные файлы таблиц SOAP', filename=file.name)
            refs[file.name] = store.put_artifact_file(project_id, file, role='soap-input',
                                                      media_type='application/octet-stream').to_dict()
        record_inputs(store, project_id, refs)
        return refs


def _private_copy(source, target):
    """A native process gets a separate inode, preferably a copy-on-write clone."""
    with source.open('rb') as reader, target.open('xb') as writer:
        clone = getattr(fcntl, 'FICLONE', None)
        if clone is not None:
            try:
                fcntl.ioctl(writer.fileno(), clone, reader.fileno())
                return
            except OSError:
                pass
        shutil.copyfileobj(reader, writer, 1024**2)


def check_spice_paths(directory, filenames):
    """FURNSH in the shipped CSPICE accepts resolved kernel names up to 255 bytes."""
    if directory is None:
        return
    for field in ('tls_path','eph_path','gm_path'):
        name = filenames.get(field)
        if isinstance(name,str) and Path(name).name==name:
            length = len(os.fsencode(directory.resolve()/name))
            if length>255:
                raise PlannerError('SOAP_KERNEL_PATH_LIMIT','Путь ядра SPICE превышает предел FURNSH; нужен более короткий каталог задания',
                                   field=field,bytes=length,maximum_bytes=255)


def prepare_files(store, project_id, destination, refs):
    destination.mkdir(parents=True, exist_ok=False)
    if store is None or not project_id:
        source = catalogue_root()/'Files'
        if source.is_dir():
            for file in source.iterdir():
                if file.is_file():
                    _private_copy(file, destination/file.name)
        return
    for name, raw in refs.items():
        if not isinstance(name, str) or name in ('', '.', '..') or Path(name).name != name or '\\' in name:
            raise PlannerError('SOAP_INPUT_INVALID', 'Нужно имя файла в каталоге Files')
        ref = ArtifactRef.from_dict(raw)
        if ref.relative_path != f'objects/sha256/{ref.sha256[:2]}/{ref.sha256}':
            raise PlannerError('SOAP_INPUT_INVALID', 'Нужна ссылка на объект CAS')
        # A private native input view. The CAS stays in the owning project.
        source = store.artifact_path(project_id, ref)
        _private_copy(source, destination/name)


def requires_soap(value):
    """Recognize a declared native payload in the submitted MSB snapshot."""
    if isinstance(value, dict):
        return 'soap_payload' in value or any(requires_soap(v) for v in value.values() if isinstance(v,(dict,list)))
    return isinstance(value,list) and any(requires_soap(v) for v in value if isinstance(v,(dict,list)))
