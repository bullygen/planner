"""Streaming content identities for the standalone simulator and its cache."""

import hashlib
import inspect
import json
from functools import lru_cache
from importlib import metadata
from pathlib import Path

from soap_adapter.errors import SoapAdapterError


def file_digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _stamp(path):
    value = path.stat()
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


@lru_cache(maxsize=2048)
def _cached_hash(path, stamp):
    return file_digest(path)


def content_hash(path):
    path = Path(path).resolve()
    before = _stamp(path)
    result = _cached_hash(path, before)
    if _stamp(path) != before:
        raise SoapAdapterError('0953_PROVENANCE_INPUT_CHANGED', 'File changed while hashing', path=str(path))
    return result


def digest(value):
    hasher = hashlib.sha256()
    if isinstance(value, bytes):
        hasher.update(value)
    else:
        if hasattr(value, 'to_dict'):
            value = value.to_dict()
        encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        for chunk in encoder.iterencode(value):
            hasher.update(chunk.encode())
    return hasher.hexdigest()


def implementation_manifest(cls):
    module = Path(inspect.getfile(cls)).resolve()
    declared = getattr(cls, 'IMPLEMENTATION_FILES', {})
    packages = getattr(cls, 'IMPLEMENTATION_PACKAGES', ())
    paths = {'module': module, **{key: module.parent / path for key, path in declared.items()}}
    return {'files': {key: content_hash(path) for key, path in sorted(paths.items())},
            'packages': {name: metadata.version(name) for name in sorted(set(packages))}}
