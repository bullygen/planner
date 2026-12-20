"""Training L1/L2: компактное evidence отчёта без чтения массива benchmark records."""

from planner.domain import ArtifactRef, BenchmarkRun
from planner.errors import PlannerError
from planner.plugins.training.core.storage import publish_json, read_json
from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import (
    validate_gate_evidence,
)
from planner.storage.local_project_store import file_digest, safe_path


def publish_summary(planner, evidence, results_ref):
    """Те же метаданные, что в полном результате; records остаются по CAS ссылке."""
    validate_gate_evidence(evidence)
    value = {key: evidence[key] for key in ('metrics', 'versions', 'configuration', 'model_hash', 'dataset_hash', 'objective_definitions')}
    return publish_json(planner, 'benchmark-summary', {
        'schema_version': 'planner-benchmark-summary-1.0', **value, 'results_ref': results_ref.to_dict()})


def read_summary(planner, record):
    """Сверить сводку с BenchmarkRun или с допуском и потоково проверить полный файл."""
    keys = ('configuration', 'metrics', 'model_hash', 'dataset_hash')
    if isinstance(record, BenchmarkRun):
        refs = [ref for ref in record.artifacts if ref.role == 'benchmark-summary']
        if not refs:
            raise PlannerError('BENCHMARK_EVIDENCE_REQUIRED', 'Для оценки модели нужна сохранённая сводка контрольного прогона')
        if len(refs) != 1:
            raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Неоднозначная сводка контрольного прогона')
        summary_ref = refs[0].to_dict()
        expected = {key: getattr(record, key) for key in keys}
        saved = record.provenance.get('results_ref')
        expected['results_ref'] = saved.to_dict() if isinstance(saved, ArtifactRef) else saved
    else:
        summary_ref = record['summary_ref']
        expected = {key: record.get(key) for key in (*keys, 'versions', 'results_ref')}
    value = read_json(planner, summary_ref)
    if (not isinstance(value, dict) or value.get('schema_version') != 'planner-benchmark-summary-1.0'
            or not isinstance(value.get('results_ref'), dict) or not isinstance(value.get('versions'), dict)
            or any(value.get(key) != item for key, item in expected.items())):
        raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Контрольный прогон изменён относительно сохранённой сводки')
    reference = ArtifactRef.from_dict(value['results_ref'])
    path = safe_path(planner.artifact_store.project_path(planner.project.name), reference.relative_path)
    if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
        raise PlannerError('ARTIFACT_CORRUPTED', 'Полный benchmark результат повреждён')
    return {**validate_gate_evidence(value), 'summary_ref': summary_ref}
