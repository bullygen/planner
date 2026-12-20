"""Separate installed code from scientific inputs and run I/O."""

import os
from pathlib import Path

from soap_adapter.errors import SoapAdapterError


def application_data_root(base=Path('.')):
    """Resolve the data directory without importing the optional planner package."""
    return Path(os.environ.get('MISSION_PLANNER_DATA') or base / 'build/aps')


def soap_installation_root(application_data=None):
    root = Path(os.environ.get('MISSION_PLANNER_SOAP_ROOT',
        'external/spacecraft/soap_runtime')).expanduser().resolve()
    data = Path(application_data or application_data_root()).expanduser().resolve()
    if root == data or root.is_relative_to(data):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Исполняемая установка SOAP не может находиться в данных приложения')
    return root


def soap_data_root(application_data=None):
    """Keep autonomous runs separate from the shared installation tables."""
    root = Path(application_data or application_data_root()).expanduser().resolve()
    return root / ('system/simulators/soap' if application_data is None else 'projects/model-inputs/models/soap')


def separate_roots(root, data_root):
    root, data_root = Path(root).expanduser().resolve(), Path(data_root).expanduser().resolve()
    if root == data_root or root.is_relative_to(data_root):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Установка с исполняемым кодом должна находиться вне каталога данных')
    return root, data_root
