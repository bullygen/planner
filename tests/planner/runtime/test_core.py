"""Контракты MSB, безопасность хранения и воспроизводимость операций."""

import io
import json
import tarfile

import pytest
from msb_arch import RequestJournal, Super

from planner import MissionPlanner
from planner.domain import EngineProfile, MissionProject, ModelSnapshot, TimeWindow
from planner.domain.rules.expressions import evaluate_expression
from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor, object_schema
from planner.storage.local_project_store import ArtifactCache, ProjectStore, safe_path


def snapshot():
    """Минимальная версия контекста без физических утверждений."""
    return ModelSnapshot(frame="ICRF", name="fixture", domain="antennaarray", epoch_utc="2026-10-09T00:00:00Z",
                            horizon_s=600., time_quantum_s=5., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classic"))


def test_msb_validate_write_restore():
    """Инвариант действует на construction, write и from_dict с rollback."""
    window = TimeWindow(name="w", start_s=1., end_s=3.)
    with pytest.raises(ValueError):
        window.end_s = 0.
    assert window.end_s == 3.
    with pytest.raises(ValueError):
        TimeWindow.from_dict(window.to_dict() | {"end_s": -2.})
    with pytest.raises((ValueError, TypeError)):
        ModelSnapshot.from_dict(snapshot().to_dict() | {"time_scale": "TAI"})


def test_project_polymorphic_save_load(tmp_path):
    """Сохраняются MSB типы и содержимое вложенных сущностей."""
    store = ProjectStore(tmp_path)
    project = store.create("demo")
    project.add_item(snapshot())
    store.save("demo", project)
    restored = store.open("demo")
    assert project == restored
    assert isinstance(restored.get_item("fixture"), ModelSnapshot)
    assert restored.fingerprint() == project.fingerprint()


def test_snapshot_journal_replay_and_catalogue(tmp_path):
    """Журнал MSB переносится в другой объектный граф после перезапуска."""
    project = MissionProject(name="test")
    planner = MissionPlanner(project, journal_path=tmp_path / "journal.json")
    answer = planner.configure(project, entity=snapshot().to_dict())
    assert isinstance(answer, ModelSnapshot)
    restored = MissionProject(name="test")
    another = MissionPlanner(restored)
    journal = RequestJournal.from_entries(json.loads((tmp_path / "journal.json").read_text()))
    another.replay(journal)
    assert restored == project
    assert planner.get_catalogue()["operations"]
    assert planner.metrics.snapshot()


def test_pipeline_dependencies_and_branch_skip():
    """DAG исполняет @step и не запускает downstream после ошибки."""
    class Example(Super):
        OPERATION = "example__increment"

        def _example__increment(self, obj, attributes):
            if attributes.get("fail"):
                raise ValueError("rejected")
            return obj + 1

    planner = MissionPlanner(MissionProject(name="test"))
    planner.register_operation(Example(planner), descriptor=OperationDescriptor(
        id=Example.OPERATION, provider_id='example', provider_version='1.0', role='test',
        input_types=(int,), result_types=(int,), side_effect_class='read', execution_kind='interactive',
        parameters_schema=object_schema({'fail': {'type': 'boolean'}})))
    result = planner.pipeline({"a": {"operation": Example.OPERATION, "obj": 1},
                               "b": {"operation": Example.OPERATION, "obj": "@a"}})
    assert result.output == 3
    failed = planner.pipeline({"a": {"operation": Example.OPERATION, "obj": 1, "fail": True},
                               "b": {"operation": Example.OPERATION, "obj": "@a"}}, raise_on_error=False)
    assert failed.failed == ["a", "b"]
    assert "skip" in failed["b"]["error"].lower()


def test_concurrency_conflict(tmp_path):
    """Второй клиент не затирает сохранённое изменение первого."""
    store = ProjectStore(tmp_path)
    first = store.create("demo")
    old_hash = first.fingerprint()
    stale = store.open("demo")
    first.get_item("metadata").title = "Первая правка"
    store.save("demo", first, old_hash)
    with pytest.raises(PlannerError, match="REVISION_CONFLICT"):
        store.save("demo", stale, old_hash)


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", "x/../../bad", "x\\bad", ""])
def test_path_guard(tmp_path, path):
    """Недопустимые пользовательские пути не читают host filesystem."""
    with pytest.raises(PlannerError, match='0870_PATH_UNSAFE'):
        safe_path(tmp_path, path)


def test_symlink_and_malicious_bundle(tmp_path):
    """Даже symlink внутри корня и tar links отвергаются."""
    store = ProjectStore(tmp_path / "data")
    store.create("demo")
    (store.project_path("demo") / "files" / "link").symlink_to(tmp_path)
    with pytest.raises(PlannerError):
        store.upload("demo", "link/out", b"bad")
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(PlannerError):
        store.import_bundle("unsafe", archive)
    assert not store.project_path("unsafe").exists()


def test_artifact_bundle_trash_and_reopen(tmp_path):
    """Проект переносится self-contained и выявляет порчу bytes."""
    store = ProjectStore(tmp_path / "data")
    from planner.domain import DataProduct
    project = store.create("demo")
    ref = store.put_artifact("demo", b"large-data")
    payload = DataProduct(name="sensor", format_id="literal", data={"type": "vendor.Signal", "value": None},
                          artifacts={"input": ref})
    project.add_item(payload)
    store.save("demo", project)
    original = (store.project_path("demo") / "project.json").read_bytes()
    assert store.read_artifact("demo", ref) == b"large-data"
    store.upload("demo", "config.json", b"{}")
    token = store.trash("demo", "config.json")
    store.restore("demo", token)
    archive = store.export_bundle("demo", tmp_path / "bundle.tar.gz")
    copy = store.import_bundle("copied", archive)
    assert copy.get_item("sensor").to_dict() == payload.to_dict()
    with pytest.raises(PlannerError, match="PROJECT_EXISTS"):
        store.import_bundle("demo", archive)
    assert (store.project_path("demo") / "project.json").read_bytes() == original
    assert ProjectStore(tmp_path / "data").verify("copied")["ok"]
    assert store.read_artifact("copied", ref) == b"large-data"
    (store.project_path("copied") / ref.relative_path).write_bytes(b"corrupted!")
    assert not store.verify("copied")["ok"]
    with pytest.raises(PlannerError, match="ARTIFACT_CORRUPTED"):
        store.read_artifact("copied", ref)
    with pytest.raises(PlannerError, match="ARTIFACT_CORRUPTED"):
        store.clone("copied", "retry", initial_project=copy, references=[ref])
    assert not store.project_path("retry").exists()
    (store.project_path("copied") / ref.relative_path).unlink()
    for read in (store.artifact_path, store.read_artifact):
        with pytest.raises(PlannerError, match="0085_ARTIFACT_CORRUPTED"):
            read("copied", ref)
    assert store.read_artifact("demo", ref) == b"large-data"


def test_bounded_cache(tmp_path):
    """LRU не удерживает многогигабайтные результаты."""
    from planner.storage.local_project_store import digest
    cache = ArtifactCache(max_bytes=5)
    for index in range(3):
        path = tmp_path / str(index)
        path.write_bytes(b"abc")
        cache.read(path, digest(b"abc"))
    assert cache.size == 3
    assert len(cache.items) == 1


def test_formula_no_python_execution():
    """Физик редактирует выражения, но project не выполняет произвольный Python."""
    assert evaluate_expression("power / voltage <= 20 and state['charge'] > 10", {
        "power": 100., "voltage": 28., "state": {"charge": 50.}})
    for source in ["__import__('os').getcwd()", "state.__class__", "'x' * 100000000", "[x for x in range(3)]"]:
        with pytest.raises(PlannerError):
            evaluate_expression(source, {"state": {}})
