"""Training §§34/48: проверенный артефакт модели до её регистрации.

Подготовка проверяет TrainingRun и CAS, без torch/pickle и без добавления
ModelRegistryEntry в проект. Временное представление используется benchmark
и сбором учебных планов; наличие его в памяти не означает допуск модели.
"""

from mission_planner.domain import ModelRegistryEntry, TrainingRun
from mission_planner.errors import PlannerError


def candidate_from_training(planner, obj):
    """Проверить веса, contract, dataset, стадии и сохранённое происхождение."""
    from mission_planner.plugins.training.core.storage import by_role, read_json
    if obj.state != "COMPLETE":
        raise PlannerError("MODEL_TRAINING_INCOMPLETE", "Нужен завершённый training run")
    contract = read_json(planner, by_role(obj, "model-contract"))
    from mission_planner.plugins.training.graph_transformer.model.contracts import validate_model_contract
    validate_model_contract(contract)
    dataset_reference = by_role(obj, "dataset-manifest")
    manifest = read_json(planner, dataset_reference)
    from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_manifest
    validate_dataset_manifest(manifest)
    from mission_planner.storage.local_project_store import digest
    if (manifest != obj.dataset_manifest or manifest.get("dataset_id") != contract["training_dataset_id"]
            or digest({key: value for key, value in manifest.items() if key != "dataset_id"}) != manifest.get("dataset_id")):
        raise PlannerError("DATASET_MANIFEST_MISMATCH", "Контракт модели, TrainingRun и сохранённый dataset различаются")
    if contract.get('validation_graph_size') != manifest.get('validation_graph_size'):
        raise PlannerError('MODEL_CONTRACT_MISMATCH', 'Диапазоны validation-графов отличаются от исходного датасета')
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
        model_sources,
        trained_usage,
    )
    usage = trained_usage(obj.metrics.get('history', []), contract['checkpoint_selection']['epoch'])
    if (contract['trained_stages'] != [stage['name'] for stage in obj.config['stages']]
            or contract['head_label_sources'] != model_sources(manifest, contract['regression_heads'], obj.config['stages'], usage)):
        raise PlannerError('MODEL_LABEL_SOURCE_MISMATCH', 'Источники голов не соответствуют исходному датасету и стадиям')
    identity = digest({"configuration": obj.config, "dataset": manifest["dataset_id"], "versions": contract["versions"]})
    if identity != contract["training_run_id"]:
        raise PlannerError("MODEL_TRAINING_MISMATCH", "TrainingRun не соответствует конфигурации и версиям контракта")
    weights = by_role(obj, "model-weights")
    if weights.sha256 != contract["weights_sha256"]:
        raise PlannerError("MODEL_WEIGHTS_MISMATCH", "Веса не соответствуют контракту")
    # Чтение проверяет hash всего файла перед регистрацией; torch/pickle здесь не нужен.
    from mission_planner.storage.local_project_store import file_digest, safe_path
    path = safe_path(planner.artifact_store.project_path(planner.project.name), weights.relative_path)
    if path.stat().st_size != weights.size_bytes or file_digest(path) != weights.sha256:
        raise PlannerError("MODEL_WEIGHTS_MISMATCH", "Повреждён artifact весов")
    from mission_planner.plugins.training.core.storage import publish_json
    training_record = publish_json(planner, "model-training-record", obj.to_dict())
    from mission_planner.plugins.training.graph_transformer.evaluation.provenance import registration_evidence
    evidence = registration_evidence(planner, obj, versions=contract['versions'])
    evidence_reference = publish_json(planner, "model-training-evidence", evidence)
    return ModelRegistryEntry(name=contract["model_id"], state="EXPERIMENTAL", contract=contract,
        artifacts=[weights, by_role(obj, "model-contract"), dataset_reference, training_record, evidence_reference],
        provenance={"training_run": obj.name, "training_run_id": identity, "training_evidence": evidence['status']})


def resolve_candidate(planner, value):
    """Имя или объект TrainingRun/registry: незарегистрированные веса не теряются."""
    if isinstance(value, str):
        value = planner.project.get_item(value)
    if isinstance(value, TrainingRun):
        return candidate_from_training(planner, value)
    if not isinstance(value, ModelRegistryEntry):
        raise PlannerError("MODEL_ENTRY_REQUIRED", "Выберите завершённый TrainingRun или запись реестра модели")
    return value
