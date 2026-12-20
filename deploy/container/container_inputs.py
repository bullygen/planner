"""Install the exact standard project inputs before activating a container release."""

import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


EPHEMERIS = 'linux_p1550p2650.440t'
SOURCES = {
    EPHEMERIS: f'https://ssd.jpl.nasa.gov/ftp/eph/planets/Linux/de440t/{EPHEMERIS}',
    'de440.bsp': 'https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de440.bsp',
    'EGM2008.dat': 'https://icgem.gfz.de/getmodel/zip/'
                   'c50128797a9cb62e936337c890e4425f03f0461d7329b09a8cc8561504465340/EGM2008.zip',
}


def copy_input(stream, output, limit):
    remaining = limit
    while chunk := stream.read(1024**2):
        remaining -= len(chunk)
        if remaining < 0:
            raise ValueError('2361_INSTALL_INPUT_TOO_LARGE: превышен размер файла')
        output.write(chunk)


def gravity_table(stream, output):
    """SOAP uses the degree 2–2190 rows without the GFC prefix or final newline."""
    with tempfile.TemporaryFile() as raw:
        copy_input(stream, raw, 80_000_000)
        with ZipFile(raw) as archive:
            if archive.getinfo('EGM2008.gfc').file_size > 252_140_870:
                raise ValueError('2358_INSTALL_EGM_TOO_LARGE: превышен размер таблицы EGM2008')
            with archive.open('EGM2008.gfc') as rows:
                separator = b''
                for line in rows:
                    if line.startswith(b'gfc ') and line[3:9].strip() != b'0':
                        output.write(separator + line[3:].rstrip(b'\r\n'))
                        separator = b'\n'


def verify(path, expected):
    if path.stat().st_size == expected['size_bytes']:
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() == expected['sha256']:
                return
    raise ValueError('2360_INSTALL_INPUT_MISMATCH: размер или SHA-256 отличается от входа штатного сценария')


def ensure(target, expected, checkout):
    """Keep installed files intact. Publish new inputs only after verification."""
    source = SOURCES.get(target.name)
    try:
        if target.exists():
            verify(target, expected)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f'Подготовка {target.name} из {source or checkout}', flush=True)
        with tempfile.NamedTemporaryFile(dir=target.parent) as stage:
            with urlopen(source, timeout=90) if source else (checkout / target.name).open('rb') as stream:
                if target.name == 'EGM2008.dat':
                    gravity_table(stream, stage)
                else:
                    copy_input(stream, stage, expected['size_bytes'])
            stage.flush()
            verify(Path(stage.name), expected)
            os.link(stage.name, target)
    except (OSError, ValueError, HTTPException, BadZipFile, KeyError) as exc:
        raise RuntimeError(f'2362_INSTALL_INPUT_UNAVAILABLE: Не удалось подготовить {target} из {source or checkout}. Причина: {exc}. '
                           'Существующие файлы сохранены. Проверьте доступ к источнику или положите '
                           'эталонный файл по указанному пути и повторите установку.') from exc


def install_inputs(data):
    from aps_app.projects.inputs.examples import EXAMPLES, input_files, load
    from soap_adapter.paths import soap_data_root
    from soap_adapter.payload import DEFAULT_INPUT_FILES

    external = Path(__file__).resolve().parents[2] / 'external'
    lock = json.loads((external / 'dependency_manifests/soap-assets.lock.json').read_text())['assets']
    checkout = external / 'spacecraft/soap/Files'
    ephemeris = data / 'projects/model-inputs/models/ariadna' / EPHEMERIS
    checked = {}
    for key in EXAMPLES:
        snapshot = load(key)[1]
        # Resolve paths only after the ephemeris required by this snapshot is present.
        expected = snapshot['files'].get('ephemeris')
        if expected and ephemeris not in checked:
            ensure(ephemeris, expected, checkout)
            checked[ephemeris] = (expected['size_bytes'], expected['sha256'])
        for path, ref in input_files(data, snapshot):
            expected = ref.to_dict()
            signature = (expected['size_bytes'], expected['sha256'])
            if path in checked:
                if checked[path] != signature:
                    raise RuntimeError(f'2359_INSTALL_INPUT_CONFLICT: {key} требует другую версию файла {path.name}. Проверьте комплект сценариев.')
                continue
            verify(path, expected)
            checked[path] = signature
    for name in DEFAULT_INPUT_FILES.values():
        ensure(soap_data_root(data) / 'Files' / name, lock['Files/' + name], checkout)


if __name__ == '__main__':
    try:
        install_inputs(Path(sys.argv[1]))
    except (RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from error
