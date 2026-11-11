"""Дочерний модуль в другом каталоге сохраняет код и зависимости предков."""

import importlib.util
import sys

from mission_planner.app.registry import implementation_manifest
from mission_planner.storage.local_project_store import digest, file_digest


def classes(tmp_path, monkeypatch, *, extra=False):
    parent = tmp_path / "library"
    child = tmp_path / "extension"
    parent.mkdir()
    child.mkdir()
    (parent / "parameters.txt").write_text("library parameter")
    (child / "parameters.txt").write_text("unrelated namesake in extension")
    (child / "extra.txt").write_text("extension parameter")
    source = parent / "engine.py"
    source.write_text(
        "class Base:\n    IMPLEMENTATION_FILES = {'parameters': 'parameters.txt'}\n    IMPLEMENTATION_PACKAGES = ('pytest',)\n"
    )
    target = child / "engine.py"
    declaration = (
        "    IMPLEMENTATION_FILES = {'extra': 'extra.txt'}\n    IMPLEMENTATION_PACKAGES = ()\n"
        if extra
        else "    pass\n"
    )
    target.write_text("from provenance_test_library import Base\nclass Derived(Base):\n" + declaration)
    loaded = []
    for name, path in (("provenance_test_library", source), ("provenance_test_extension", target)):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        loaded.append(module)
    return loaded[1].Derived, parent, child


def test_inherited_paths_use_defining_module_even_if_child_has_namesake(tmp_path, monkeypatch):
    derived, parent, child = classes(tmp_path, monkeypatch)
    result = implementation_manifest(derived)
    assert result["files"]["parameters"] == file_digest(parent / "parameters.txt")
    assert result["files"]["parameters"] != file_digest(child / "parameters.txt")
    assert result["files"]["base:provenance_test_library.Base:module"] == file_digest(parent / "engine.py")
    (child / "parameters.txt").write_text("changed unrelated file")
    assert implementation_manifest(derived) == result


def test_changed_parent_code_or_parameter_invalidates_descendant_version(tmp_path, monkeypatch):
    derived, parent, _ = classes(tmp_path, monkeypatch)
    before = digest(implementation_manifest(derived))
    path = parent / "engine.py"
    path.write_text(path.read_text() + "\n# updated parent implementation\n")
    middle = digest(implementation_manifest(derived))
    assert middle != before
    (parent / "parameters.txt").write_text("updated library parameter")
    assert digest(implementation_manifest(derived)) != middle


def test_child_declarations_do_not_drop_inherited_dependencies(tmp_path, monkeypatch):
    derived, parent, child = classes(tmp_path, monkeypatch, extra=True)
    result = implementation_manifest(derived)
    assert result["files"]["extra"] == file_digest(child / "extra.txt")
    assert result["files"]["base:provenance_test_library.Base:parameters"] == file_digest(
        parent / "parameters.txt"
    )
    assert "pytest" in result["packages"]
