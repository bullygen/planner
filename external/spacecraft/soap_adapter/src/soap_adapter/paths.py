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
    return (Path(application_data or os.environ.get('MISSION_PLANNER_DATA', 'data')) /
            'system/simulators/soap').expanduser().resolve()


def separate_roots(root, data_root):
    root, data_root = Path(root).expanduser().resolve(), Path(data_root).expanduser().resolve()
    if root == data_root or root.is_relative_to(data_root):
        raise SoapAdapterError('1224_SOAP_LAYOUT_INVALID', 'Установка с исполняемым кодом должна находиться вне каталога данных')
    return root, data_root
