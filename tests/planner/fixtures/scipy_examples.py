"""Use an installed example when available and isolate each source-loaded plugin."""
import importlib.util
import sys
from pathlib import Path

import pytest


def scipy_example(source, name, *, installed=None):
    if installed and importlib.util.find_spec(installed):
        yield importlib.import_module(installed)
        return
    path = Path(__file__).resolve().parents[3] / 'tutorials' / source
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        yield module
