"""Small literal records exercise persistence/export; they are not research evidence."""

import csv
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest
from tests.fixtures.experiment import definition, observation

from planner import MissionPlanner
from planner.errors import PlannerError
from planner.plugins.experiment.runs.results import read_analysis
from planner.plugins.experiment.experiments import read_protocol
from planner.storage.local_project_store import ProjectStore


def saved_analysis(tmp_path, *, formats=None, control=None):
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("study"), artifact_store=store, control=control)
    value = definition()
    if formats is not None:
        value["formats"] = formats
    product = planner.run_task(planner.project, task="freeze_experiment_protocol", protocol=value)
    protocol = read_protocol(planner.materialize(product))
    names = []
    for case_id, gain in (("a1", 1.), ("a2", 3.), ("b1", 5.)):
        for method in ("reference", "candidate"):
            name = case_id + "-" + method
            record = observation(protocol, case_id=case_id, method_id=method, name=name, seed=1,
                                 value=10. if method == "reference" else 10. - gain)
            planner.project.add_item(record)
            names.append(name)
    # Missing metric plus an explicitly invalid run must survive the export unchanged.
    for method, options in (("reference", {"metrics": {}}), ("candidate", {"status": "INVALID"})):
        name = "failed-" + method
        planner.project.add_item(observation(protocol, seed=2, method_id=method, name=name, **options))
        names.append(name)
    result = planner.run_task(product, task="analyze_experiment", run_names=names)
    return planner, store, product, result


def test_frozen_revision_conflict_and_explicit_new_version(tmp_path):
    planner = MissionPlanner(ProjectStore(tmp_path).create("study"))
    initial = definition()
    one = planner.run_task(planner.project, task="freeze_experiment_protocol", protocol=initial)
    repeated = planner.run_task(planner.project, task="freeze_experiment_protocol", protocol=initial)
    assert repeated.name == one.name
    changed = deepcopy(initial); changed["hypothesis"] = "Changed after seeing results"
    response = planner.run_task(planner.project, task="freeze_experiment_protocol", protocol=changed, raise_on_error=False)
    assert not response.ok and "0422_EXPERIMENT_REVISION_CONFLICT" in response.error
    two = planner.run_task(one, task="revise_experiment_protocol", changes={"hypothesis": changed["hypothesis"]})
    assert two.data["revision"] == 2 and two.data["parent_protocol_hash"] == one.data["protocol_hash"]
    assert one.data["hypothesis"] == initial["hypothesis"]


def test_saved_analysis_reopens_and_view_never_recomputes(tmp_path, monkeypatch):
    planner, store, _, result = saved_analysis(tmp_path)
    store.save("study", planner.project)
    reopened = MissionPlanner(store.open("study"), artifact_store=store)
    def forbidden(*args, **kwargs):
        pytest.fail("Opening/exporting must not recompute statistics or run a model")
    monkeypatch.setattr("planner.physics.statistics.statistics.family_interval", forbidden)
    before = reopened.project.fingerprint()
    report = reopened.run_task(reopened.project.get_item(result.name), task="experiment_analysis_view")
    assert reopened.project.fingerprint() == before
    assert report["run_status_counts"] == {"VALID": 6, "UNKNOWN": 1, "INVALID": 1}
    assert not report["matrix_complete"]
    assert "record_hashes" not in report
    exported = reopened.run_task(reopened.project.get_item(result.name), task="export_experiment")
    bundle = store.read_artifact("study", exported.artifacts["publication.zip"])
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name, entry in manifest["files"].items():
            data = archive.read(name)
            assert hashlib.sha256(data).hexdigest() == entry["sha256"] and len(data) == entry["size_bytes"]
        records = json.loads(archive.read("runs.json"))
        assert manifest["record_hashes"] == [row["record_hash"] for row in report["run_sources"]]
        rows = list(csv.DictReader(io.StringIO(archive.read("measurements.csv").decode())))
        assert len(records) == len(rows) == 8
        assert next(row for row in rows if row["run_status"] == "UNKNOWN")["value"] == ""
        assert len([row for row in rows if row["run_status"] == "INVALID"]) == 1
        comparison = list(csv.DictReader(io.StringIO(archive.read("comparisons.csv").decode())))[0]
        assert float(comparison["mean_improvement"]) == pytest.approx(3.5)
        assert comparison["families"] == "2" and comparison["complete_pairs"] == "3"
        assert archive.read("comparison-001-001.pdf").startswith(b"%PDF")
        assert archive.read("comparison-001-001.png").startswith(b"\x89PNG")
        assert b"<svg" in archive.read("comparison-001-001.svg")
        table = archive.read("comparisons.tex").decode()
        assert "\\begin{tabular}" in table and "3/6" in table
    assert not list((store.project_path("study") / "tmp").glob("experiment-export-*"))


def test_standalone_plotting_has_identical_bytes_without_aps(tmp_path):
    planner, store, _, result = saved_analysis(tmp_path / "store", formats=["svg", "pdf", "png"])
    exported = planner.run_task(result, task="export_experiment")
    directory = tmp_path / "publication"; directory.mkdir()
    for name in ("protocol.json", "analysis.json", "plotting.py"):
        (directory / name).write_bytes(store.read_artifact("study", exported.artifacts[name]))
    script = "import runpy, sys; sys.argv = ['plotting.py']; runpy.run_path('plotting.py', run_name='__main__'); "
    script += "assert not any(name == 'planner' or name.startswith('planner.') for name in sys.modules)"
    subprocess.run([sys.executable, "-I", "-c", script], cwd=directory, check=True, timeout=20)
    for path in sorted(directory.glob("comparison-*")):
        assert path.read_bytes() == store.read_artifact("study", exported.artifacts[path.name])


def test_parquet_preserves_nulls_and_failed_rows(tmp_path):
    pq = pytest.importorskip("pyarrow.parquet")
    planner, store, _, result = saved_analysis(tmp_path / "store", formats=["parquet"])
    exported = planner.run_task(result, task="export_experiment")
    path = tmp_path / "measurements.parquet"
    path.write_bytes(store.read_artifact("study", exported.artifacts[path.name]))
    table = pq.read_table(path, use_threads=False)
    assert table.num_rows == 8
    assert table["value"].null_count == 1
    assert table["seed"].type.bit_width == 64
    assert "INVALID" in table["run_status"].to_pylist()


def test_mutated_source_cannot_change_saved_publication(tmp_path):
    planner, _, _, result = saved_analysis(tmp_path, formats=["csv"])
    source = planner.project.get_item("a1-candidate")
    source.data["metrics"]["duration"]["value"] = -1.
    response = planner.run_task(result, task="export_experiment", raise_on_error=False)
    assert not response.ok and "0420_EXPERIMENT_RESULT_CHANGED" in response.error
    altered = result.clone(); altered.data["recorded_runs"] = 900
    with pytest.raises(PlannerError, match="EXPERIMENT_RESULT_CHANGED"):
        read_analysis(altered)


def test_cancellation_and_quota_do_not_publish_partial_report(tmp_path, monkeypatch):
    planner, store, _, result = saved_analysis(tmp_path, formats=["csv"])
    before = {item.name for item in planner.project.get_items()}
    def cancelled():
        raise PlannerError("0196_CANCELLED", "Test cancellation")
    planner.control = cancelled
    response = planner.run_task(result, task="export_experiment", raise_on_error=False)
    assert not response.ok and "CANCELLED" in response.error
    planner.control = None
    root = store.project_path("study")
    scan = Path.rglob
    staging = []
    def unstable_scan(directory, pattern):
        yield from scan(directory, pattern)
        if directory == root:
            staging.extend((root / "tmp").glob("experiment-export-*"))
            yield root / "runs" / ".writing-renamed"
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rglob", unstable_scan)
        response = planner.run_task(result, task="export_experiment", raise_on_error=False)
        assert not response.ok and "STORAGE_BUSY" in response.error
        assert not staging  # Fail before creating any report files.
    store.quota_bytes = 1
    response = planner.run_task(result, task="export_experiment", raise_on_error=False)
    assert not response.ok and "0960_QUOTA_EXCEEDED" in response.error
    assert {item.name for item in planner.project.get_items()} == before
    assert not list((root / "tmp").glob("experiment-export-*"))


def test_export_rejects_reordered_runs(tmp_path):
    from planner.plugins.experiment.runs.export import export_saved
    planner, _, product, result = saved_analysis(tmp_path / "store", formats=["json"])
    report = planner.run_task(result, task="experiment_analysis_view")
    records = [planner.project.get_item(source["name"]).data for source in reversed(report["run_sources"])]
    with pytest.raises(PlannerError, match="EXPERIMENT_RESULT_CHANGED"):
        export_saved(product.data, report, records, tmp_path)
