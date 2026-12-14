"""Separate installed code from scientific inputs and run I/O."""

import os
from pathlib import Path

from soap_adapter.errors import SoapAdapterError


def application_data_root(base=Path('.')):
    """Resolve the data directory without importing the optional planner package."""
    configured = os.environ.get('MISSION_PLANNER_DATA')
    if configured:
        return Path(configured)
    root = base / 'build/aps'
    old = base / 'data'
    if not root.exists() and ((old / 'projects').is_dir() or (old / 'system/jobs.sqlite').is_file()
                              or (old / 'aps.sqlite').is_file()):
        return old
    return root


def soap_installation_root(application_data=None):
    root = Path(os.environ.get('MISSION_PLANNER_SOAP_ROOT',
        'external/spacecraft/soap_runtime')).expanduser().resolve()
    data = Path(application_data or application_data_root()).expanduser().resolve()
    if root == data or root.is_relative_to(data):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Исполняемая установка SOAP не может находиться в данных приложения')
    return root


def soap_data_root(application_data=None):
    """Keep earlier standalone runs available without creating an empty legacy store."""
    root = Path(application_data or application_data_root()).expanduser().resolve()
    if application_data is None and not os.environ.get('MISSION_PLANNER_DATA'):
        old = Path('data/system/simulators/soap')
        if (old / 'Files').is_dir() or any((old / 'history').glob('*/result.json')):
            return old.resolve()
    legacy = root / 'system/simulators/soap'
    current = root / 'projects/model-inputs/models/soap'
    if application_data is None or ((legacy / 'Files').is_dir() and not (current / 'Files').is_dir()):
        return legacy
    return current


def separate_roots(root, data_root):
    root, data_root = Path(root).expanduser().resolve(), Path(data_root).expanduser().resolve()
    if root == data_root or root.is_relative_to(data_root):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Установка с исполняемым кодом должна находиться вне каталога данных')
    return root, data_root
