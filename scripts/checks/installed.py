"""Verify an installed distribution against its own RECORD, without checkout imports."""

import base64
import csv
import hashlib
from importlib import metadata
from io import StringIO
from pathlib import Path, PurePosixPath


def installed_files(name):
    distribution = metadata.distribution(name)
    paths = set()
    for relative, checksum, _size in csv.reader(StringIO(distribution.read_text('RECORD') or '')):
        item = PurePosixPath(relative)
        if item.parts[0] not in {'planner', 'aps_app', 'gds', 'soap_adapter'}:
            continue
        path = Path(distribution.locate_file(item)).resolve()
        if not checksum:
            if path.suffix == '.pyc':
                continue
            raise RuntimeError(f'2528_CHECK_WHEEL_RECORD: Нет RECORD hash: {item}')
        algorithm, expected = checksum.split('=', 1)
        with path.open('rb') as stream:
            value = hashlib.file_digest(stream, algorithm).digest()
        if base64.urlsafe_b64encode(value).rstrip(b'=').decode() != expected:
            raise RuntimeError(f'2527_CHECK_WHEEL_MODIFIED: Содержимое установленного wheel изменилось: {item}')
        paths.add(path)
    if not paths:
        raise RuntimeError(f'2483_CHECK_IMPORT_SOURCE: Нет файлов wheel {name}; editable/source import недопустим')
    return distribution.version, paths
