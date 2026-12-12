"""Separate installed code from scientific inputs and run I/O."""

import os
from pathlib import Path

from soap_adapter.errors import SoapAdapterError


def soap_installation_root(application_data=None):
    root = Path(os.environ.get('MISSION_PLANNER_SOAP_ROOT',
        'external/spacecraft/soap_runtime')).expanduser().resolve()
    data = Path(application_data or os.environ.get('MISSION_PLANNER_DATA', 'data')).expanduser().resolve()
    if root == data or root.is_relative_to(data):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Исполняемая установка SOAP не может находиться в данных приложения')
    return root


def soap_data_root(application_data=None):
    """Choose one complete input location. Keep standalone history at its original default."""
    root = Path(application_data or os.environ.get('MISSION_PLANNER_DATA', 'data')).expanduser().resolve()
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
