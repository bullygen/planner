"""Publication files from saved measurements and statistics, without recomputation."""

import csv
import json
import shutil
import zipfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment import experiment_plotting
from mission_planner.storage.local_project_store import file_digest, json_bytes

MEASUREMENT_FIELDS = ("record_hash", "protocol_hash", "case_id", "family_id", "split", "method_id", "seed",
    "run_status", "metric_id", "value", "unit", "metric_status", "scope", "reason", "source_value", "source_unit",
    "source_ref", "identifiable", "predicted", "model_identity", "hardware_identity")
COMPARISON_FIELDS = ("metric_id", "unit", "split", "baseline", "candidate", "expected_pairs", "complete_pairs",
    "families", "mean_improvement", "ci_lower", "ci_upper", "confidence", "conditional_on_joint_validity", "excluded")


def measurement_rows(record):
    for key, metric in sorted(record["metrics"].items()):
        row = {field: record[field] for field in ("record_hash", "protocol_hash", "case_id", "family_id", "split", "method_id", "seed")}
        row.update(run_status=record["status"], metric_id=key,
                   metric_status=metric["status"], **{field: metric[field] for field in
                   ("value", "unit", "scope", "reason", "source_value", "source_unit", "source_ref", "identifiable", "predicted")})
        row.update({key: record["provenance"].get(key) for key in ("model_identity", "hardware_identity")})
        yield row


def comparison_rows(analysis):
    for row in analysis["comparisons"]:
        statistic = row["improvement"]
        interval = statistic["interval"] or [None, None]
        yield {**{key: row[key] for key in ("metric_id", "unit", "split", "baseline", "candidate", "expected_pairs",
                                          "complete_pairs", "conditional_on_joint_validity")},
               "families": statistic["families"], "mean_improvement": statistic["mean"], "ci_lower": interval[0],
               "ci_upper": interval[1], "confidence": statistic.get("confidence"),
               "excluded": json.dumps(row["excluded"], sort_keys=True, ensure_ascii=False)}


def _tex(value):
    escapes = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
               "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    if value is None:
        return "---"
    return "".join(escapes.get(char, char) for char in (f"{value:.6g}" if isinstance(value, float) else str(value)))


def _parquet_schema():
    try:
        import pyarrow as pa
    except ImportError as error:
        raise PlannerError("PUBLICATION_DEPENDENCY_MISSING", "Для Parquet установите asc-mission-planner[publication]") from error
    types = {"seed": pa.int64(), "value": pa.float64(), "source_value": pa.float64(),
             "identifiable": pa.bool_(), "predicted": pa.bool_()}
    return pa.schema([(key, types.get(key, pa.string())) for key in MEASUREMENT_FIELDS])


def export_saved(protocol, analysis, records, directory, *, check=lambda: None):
    """Write files into a fresh staging directory; caller publishes atomically in CAS.

    records is consumed once. No scientific engine or statistical estimator is called.
    JSON and plotting source are always included for lineage and reconstruction.
    """
    directory = Path(directory)
    formats = set(protocol["artifact_policy"]["formats"])
    schema = _parquet_schema() if "parquet" in formats else None  # Fail before partial output.
    if analysis["protocol_hash"] != protocol["protocol_hash"]:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Отчёт относится к другому протоколу")
    for name, value in (("protocol.json", protocol), ("analysis.json", analysis)):
        (directory / name).write_bytes(json_bytes(value) + b"\n")
    shutil.copyfile(experiment_plotting.__file__, directory / "plotting.py")
    # Fixed dependencies, including the actual plotting version, travel with the data.
    dependencies = {}
    for package in ("asc-mission-planner", "matplotlib", "numpy", "scipy", "pyarrow"):
        try:
            dependencies[package] = version(package)
        except PackageNotFoundError:
            dependencies[package] = None
    (directory / "plotting-requirements.txt").write_text(
        f'matplotlib=={dependencies["matplotlib"]}\nnumpy=={dependencies["numpy"]}\n', encoding="utf-8")
    (directory / "README.txt").write_text(
        "Stored measurements and comparisons; no mission is executed when opening these files.\n"
        "Positive signed improvement favours the candidate. CIs use independent family means.\n"
        "Empty CSV values, JSON null and Parquet null mean unavailable, never zero.\n"
        "Invalid/unknown runs remain in runs.json and measurements tables.\n"
        "Recreate plots: python -m pip install -r plotting-requirements.txt\n"
        "Then: python plotting.py --directory . --formats svg pdf png\n"
        "manifest.json records file SHA-256 and source record identities.\n", encoding="utf-8")
    from contextlib import ExitStack
    record_hashes = []
    with ExitStack() as stack:
        output = stack.enter_context((directory / "runs.json").open("wb"))
        output.write(b"[\n")
        csv_writer = None
        if "csv" in formats:
            csv_writer = csv.DictWriter(stack.enter_context((directory / "measurements.csv").open("w", encoding="utf-8", newline="")),
                                        fieldnames=MEASUREMENT_FIELDS)
            csv_writer.writeheader()
        parquet = None
        if schema is not None:
            import pyarrow as pa
            import pyarrow.parquet as pq
            parquet = stack.enter_context(pq.ParquetWriter(directory / "measurements.parquet", schema, compression="zstd"))
        batch = []
        for index, record in enumerate(records):
            check()
            record_hashes.append(record["record_hash"])
            output.write((b",\n" if index else b"") + json_bytes(record))
            for row in measurement_rows(record):
                if csv_writer is not None:
                    csv_writer.writerow(row)
                if parquet is not None:
                    batch.append(row)
                    if len(batch) >= 1024:
                        parquet.write_table(pa.Table.from_pylist(batch, schema=schema))
                        batch.clear()
        if parquet is not None and batch:
            parquet.write_table(pa.Table.from_pylist(batch, schema=schema))
        output.write(b"\n]\n")
    if record_hashes != analysis["record_hashes"]:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Набор записей не совпадает с сохранённым анализом")
    check()
    if "csv" in formats:
        with (directory / "comparisons.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=COMPARISON_FIELDS)
            writer.writeheader()
            writer.writerows(comparison_rows(analysis))
    if "tex" in formats:
        with (directory / "comparisons.tex").open("w", encoding="utf-8") as stream:
            stream.write("% Saved family-level comparisons. Missing estimates are ---.\n\\begin{tabular}{llllrrrr}\n")
            stream.write("Metric & Unit & Split & Candidate / baseline & Families & Pairs & Improvement & CI \\\\\n\\hline\n")
            for row in comparison_rows(analysis):
                values = [row["metric_id"], row["unit"], row["split"], row["candidate"] + " / " + row["baseline"],
                          row["families"], f'{row["complete_pairs"]}/{row["expected_pairs"]}', row["mean_improvement"]]
                ci = "---" if row["ci_lower"] is None else f'[{row["ci_lower"]:.6g}, {row["ci_upper"]:.6g}]'
                stream.write(" & ".join(_tex(value) for value in [*values, ci]) + " \\\\\n")
            stream.write("\\end{tabular}\n")
    plot_formats = sorted(formats & {"svg", "pdf", "png"})
    if plot_formats:
        experiment_plotting.plot_saved(protocol, analysis, directory, plot_formats, check=check)
    check()
    files = {path.name: {"sha256": file_digest(path),
                        "size_bytes": path.stat().st_size} for path in sorted(directory.iterdir()) if path.is_file()}
    manifest = {"schema_version": "experiment-export-1.0", "protocol_hash": protocol["protocol_hash"],
                "analysis_hash": analysis["analysis_hash"], "record_hashes": record_hashes,
                "software": dependencies, "files": files}
    (directory / "manifest.json").write_bytes(json_bytes(manifest) + b"\n")
    return manifest


def archive_export(directory, destination, *, check=lambda: None):
    """Deterministic member names/times; stream each file into the downloadable bundle."""
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(Path(directory).iterdir()):
            check()
            info = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as output:
                while chunk := source.read(1024 * 1024):
                    check()
                    output.write(chunk)
