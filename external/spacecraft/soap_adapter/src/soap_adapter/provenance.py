"""L3 spacecraft/svlbi: версия активной установки SOAP и её физических входов."""

import json
from pathlib import Path

from soap_adapter.hashing import content_hash
from soap_adapter.errors import SoapAdapterError
from soap_adapter.paths import soap_installation_root, soap_data_root


def _asset_files(root, ancestors=frozenset()):
    """В том числе каталоги-ссылки на закреплённые assets; цикл не пропускается молча."""
    state = root.stat()
    identity = state.st_dev, state.st_ino
    if identity in ancestors:
        raise SoapAdapterError("0952_PROVENANCE_ASSET_CYCLE", "Циклическая ссылка в физических данных", path=str(root))
    for path in sorted(root.iterdir()):
        if path.is_dir():
            yield from _asset_files(path, ancestors | {identity})
        elif path.is_file():
            yield path


def soap_manifest(root, *, data_root=None):
    """Активный binary и фактические Files: изменение asset тоже меняет версию."""
    root = Path(root)
    data_root = Path(data_root) if data_root is not None else root / 'data'
    status_file, binary = root / "status.json", root / "build/soap"
    soap = json.loads(status_file.read_text()).get("active") if status_file.is_file() else None
    if soap:
        soap = {key: value for key, value in soap.items() if key not in ("installed_at", "published_at", "release_url")}
        soap["actual_binary_sha256"] = content_hash(binary) if binary.is_file() else None
        assets = data_root / "Files"
        soap["actual_assets_sha256"] = {path.relative_to(assets).as_posix(): content_hash(path)
                                        for path in _asset_files(assets)} if assets.is_dir() else {}
        libraries = root / "libs"
        soap["actual_libraries_sha256"] = {path.relative_to(libraries).as_posix(): content_hash(path)
                                           for path in _asset_files(libraries)} if libraries.is_dir() else {}
    return soap


def installation_assets(root, *, data_root=None, hasher=content_hash):
    """Фактические Files/libs даже у ещё не сертифицированной тестовой установки.

    Отсутствие каталога остаётся null, пустой каталог — пустым отображением.
    Эта опись не объявляет установку READY и не меняет её lifecycle.
    """
    root = Path(root)
    data_root = Path(data_root) if data_root is not None else root / 'data'
    folders = {'Files': data_root / 'Files', 'libs': root / 'libs'}
    return {name: {path.relative_to(folder).as_posix(): hasher(path)
                   for path in _asset_files(folder)} if folder.is_dir() else None
            for name, folder in folders.items()}


def external_data_manifest(payload):
    """Фактические внешние файлы полностью подготовленного входа SOAP.

    Имена соответствуют путям, которые разрешает prepare_payload. Отсутствующий
    файл записывается явно; имя пути никогда не выдаётся за hash содержимого.
    """
    paths = {'filenames.input.' + key: value for key, value in payload.get('filenames', {}).get('input', {}).items() if value}
    paths.update({'geometry.' + key: payload['geometry'][key] for key in ('vtk_file', 'hdf5_file', 'vtk_coeffs')
                  if payload.get('geometry', {}).get(key)})
    if payload.get('simulation', {}).get('orbit_file'):
        paths['simulation.orbit_file'] = payload['simulation']['orbit_file']
    dependencies = {}
    for key, value in sorted(paths.items()):
        path = Path(value)
        dependencies[key] = {'path': str(path), 'sha256': content_hash(path) if path.is_file() else None,
                             'size_bytes': path.stat().st_size if path.is_file() else None}
    return dependencies


def execution_manifest(payload, simulator, input_path):
    """Фактический parser/adapter, executable, upstream и данные native вызова."""
    from soap_adapter.hashing import implementation_manifest
    executable = simulator.lifecycle.executable
    return {'input_sha256': content_hash(input_path),
            'adapter': {'version': simulator.ADAPTER_VERSION, 'implementation': implementation_manifest(type(simulator))},
            'upstream': simulator.lifecycle.status().get('active'),
            'executable_sha256': content_hash(executable) if executable.is_file() else None,
            'installation': soap_manifest(simulator.root, data_root=simulator.data_root),
            'external_data': external_data_manifest(payload)}

