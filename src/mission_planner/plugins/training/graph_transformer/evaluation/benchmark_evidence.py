"""Training L1/L2: компактное evidence отчёта без чтения массива benchmark records."""

from mission_planner.domain import ArtifactRef
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import publish_json, read_json
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_gates import (
    validate_gate_evidence,
)
from mission_planner.storage.local_project_store import file_digest, safe_path


def publish_summary(planner, evidence, results_ref):
    """Те же метаданные, что в полном результате; records остаются по CAS ссылке."""
    validate_gate_evidence(evidence)
    value = {key: evidence[key] for key in ('metrics', 'versions', 'configuration', 'model_hash', 'dataset_hash', 'objective_definitions')}
    return publish_json(planner, 'benchmark-summary', {
        'schema_version': 'planner-benchmark-summary-1.0', **value, 'results_ref': results_ref.to_dict()})


def read_summary(planner, benchmark, contract):
    """Проверить immutable summary и hash полного файла потоково, без JSON records."""
    references = [ref for ref in benchmark.artifacts if ref.role == 'benchmark-summary']
    if not references:
        return None  # Архив без compact evidence не получает выдуманного допуска.
    if len(references) != 1:
        raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Неоднозначный compact benchmark evidence')
    value = read_json(planner, references[0])
    saved_reference = benchmark.provenance.get('results_ref')
    if isinstance(saved_reference, ArtifactRef):
        saved_reference = saved_reference.to_dict()
    if (value.get('schema_version') != 'planner-benchmark-summary-1.0'
            or any(value.get(key) != getattr(benchmark, key) for key in ('metrics', 'configuration', 'model_hash', 'dataset_hash'))
            or value.get('results_ref') != saved_reference):
        raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Benchmark изменён относительно сохранённого summary')
    if value['model_hash'] != contract['weights_sha256'] or value['dataset_hash'] != contract['training_dataset_id']:
        raise PlannerError('BENCHMARK_MODEL_MISMATCH', 'Benchmark относится к другим весам или dataset')
    _verify_results(planner, value)
    validate_gate_evidence(value)
    return {**value, 'summary_ref': references[0].to_dict()}


def _verify_results(planner, value):
    """Потоковый hash полного evidence не загружает массив records в RAM."""
    reference = ArtifactRef.from_dict(value['results_ref'])
    path = safe_path(planner.artifact_store.project_path(planner.project.name), reference.relative_path)
    if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
        raise PlannerError('ARTIFACT_CORRUPTED', 'Полный benchmark результат повреждён')


def read_approval_summary(planner, approval):
    """Повторно проверить compact evidence уже сохранённого допуска модели."""
    value = read_json(planner, approval['summary_ref'])
    keys = ('configuration', 'metrics', 'versions', 'model_hash', 'dataset_hash', 'results_ref')
    if (value.get('schema_version') != 'planner-benchmark-summary-1.0'
            or any(value.get(key) != approval.get(key) for key in keys)):
        raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Сохранённый допуск изменён относительно summary')
    _verify_results(planner, value)
    return validate_gate_evidence(value)
