"""Training §43: паспорт датасета из сохранённых входов, без запуска моделей."""

import json
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json, require_storage
from mission_planner.storage.local_project_store import atomic_json, digest


def selected_engine_profiles(planner, scenario):
    """Зафиксировать выбранные L3/L4 при создании instance, не исполняя их."""
    return {kind: planner.registry.resolve(kind, scenario).spec.to_dict()
            for kind in ("twin", "observation", "science") if getattr(scenario.profile, kind)}


def _engines(entries):
    """Объединить только одинаковые версии; разные реализации не скрываются."""
    result = {}
    for entry in entries:
        fields = {key: value for key, value in entry.items() if key not in ("scenarios", "splits")}
        item = result.setdefault(digest(fields), {**fields, "scenarios": set(), "splits": set()})
        for key in ("scenarios", "splits"):
            item[key].update(entry[key])
    return [{**item, "scenarios": sorted(item["scenarios"]), "splits": sorted(item["splits"])}
            for _, item in sorted(result.items())]


def source_metadata(planner, reference, *, validate_input=None):
    """Один проход по instances; в памяти только набор версий и счётчики."""
    versions, engines, count = {}, [], 0
    for row in iter_records(planner, reference):
        instance = read_json(planner, row["reference"])
        if validate_input is not None:
            validate_input(row, instance)
        if not instance.get("domain_versions") or not isinstance(instance.get("engine_profiles"), dict):
            raise PlannerError("DATASET_SOURCE_METADATA_MISSING",
                               "В instance нет сохранённых версий схем/L3/L4; пересоздайте входы датасета")
        for key, value in instance["domain_versions"].items():
            if not isinstance(value, str) or not value:
                raise PlannerError("DATASET_SOURCE_METADATA_INVALID", "Версия схемы должна быть непустой строкой")
            versions.setdefault(key, set()).add(value)
        scene = instance["intent"]["scenario"]
        expected = {kind for kind in ("twin", "observation", "science") if scene["profile"].get(kind)}
        if set(instance["engine_profiles"]) != expected:
            raise PlannerError("DATASET_SOURCE_METADATA_MISSING", "Сохранены не все выбранные профили L3/L4")
        for kind, spec in instance["engine_profiles"].items():
            if (spec["kind"] != kind or spec["plugin_id"] != scene["profile"][kind]
                    or scene["scenario"] not in spec["scenarios"]):
                raise PlannerError("DATASET_SOURCE_METADATA_INVALID", "Паспорт движка не соответствует профилю instance")
            engines.append({"kind": kind, "engine_id": spec["plugin_id"], "version": spec["plugin_version"],
                            "implementation_digest": spec["implementation_digest"], "contract_version": spec["contract_version"],
                            "selection": "configured", "scenarios": [scene["scenario"]], "splits": [row["split"]]})
        from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
            validate_instance,
        )
        validate_instance(instance)
        # Не накапливать по три engine records на каждый instance большого набора.
        engines = _engines(engines)
        count += 1
    return {"instance_count": count, "domain_versions": {key: sorted(value) for key, value in sorted(versions.items())},
            "simulators": [entry for entry in engines if entry["kind"] == "twin"],
            "l4_generators": [entry for entry in engines if entry["kind"] != "twin"]}


def merge_source_metadata(first, second):
    """Сохранить все версии обоих наборов, включая неизменные holdout inputs."""
    versions = {}
    for source in (first, second):
        for key, values in source["domain_versions"].items():
            versions.setdefault(key, set()).update(values)
    return {"domain_versions": {key: sorted(value) for key, value in sorted(versions.items())},
            **{key: _engines([*first[key], *second[key]]) for key in ("simulators", "l4_generators")}}


@lru_cache(maxsize=1)
def _validator():
    schema = json.loads(files(__package__).joinpath('schemas/dataset-manifest-1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_dataset_manifest(value):
    """Проверить конечный JSON, обязательные поля, counts и content identity."""
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError("DATASET_MANIFEST_INVALID", "Manifest должен быть конечным JSON") from error
    errors = list(_validator().iter_errors(value))
    if errors:
        raise PlannerError("DATASET_MANIFEST_INVALID", "Неполный или неверный DatasetManifest",
                           paths=[list(error.absolute_path) for error in errors])
    from mission_planner.plugins.training.graph_transformer.inference.graph_size_ood import validate_ranges
    validate_ranges(value.get('validation_graph_size'), error_code='DATASET_MANIFEST_INVALID',
                    maximum_instances=value['splits'].get('validation', 0))
    # JSON Schema date-time зависит от optional format dependencies. Проверяем
    # календарь и явный часовой пояс стандартной библиотекой в любой поставке.
    try:
        stamp = datetime.fromisoformat(value["created_at"])
        if stamp.tzinfo is None:
            raise ValueError("timezone required")
    except ValueError as error:
        raise PlannerError("DATASET_MANIFEST_INVALID", "created_at требует корректное время с часовым поясом") from error
    if value["dataset_id"] != digest({key: item for key, item in value.items() if key != "dataset_id"}):
        raise PlannerError("DATASET_MANIFEST_MISMATCH", "Hash manifest не соответствует dataset_id")
    if (sum(value["splits"].values()) != value["episode_count"]
            or sum(value["sources"].values()) != value["episode_count"]
            or value["expensive_rollout_count"] > value["episode_count"]
            or sum(value["statistics"]["measured_by_split"].values()) != value["expensive_rollout_count"]
            or any(count > value["splits"].get(split, 0) for split, count in value["statistics"]["measured_by_split"].items())):
        raise PlannerError("DATASET_MANIFEST_INVALID", "Счётчики splits/rollouts противоречат числу episodes")
    if any(key in value and value[key] != item for key, item in value["statistics"].items()):
        raise PlannerError("DATASET_MANIFEST_INVALID", "Statistics противоречит полям manifest")
    for head, entry in value['head_label_sources'].items():
        from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
            require_physical_origin,
        )
        require_physical_origin(head, entry['source'])
        if any(count > value['splits'].get(split, 0) for split, count in entry['counts'].items()):
            raise PlannerError('DATASET_MANIFEST_INVALID', 'Число labels головы превышает split', head=head)
    for head, stats in value['target_normalization'].items():
        entry = value['head_label_sources'].get(head)
        if entry is None or not entry['counts'].get('train') or stats['count'] != entry['counts']['train']:
            raise PlannerError('DATASET_MANIFEST_INVALID', 'Нормировка target требует его train labels и источника', head=head)
    measured = value['head_label_sources'].get('p_simulation_success', {}).get('counts', {})
    if measured != value['statistics']['measured_by_split']:
        raise PlannerError('DATASET_MANIFEST_INVALID', 'Число физических labels не совпадает с provenance голов')
    return value


def finalize_manifest(planner, value):
    """Время первой публикации сохраняется при повторе того же содержимого run."""
    require_storage(planner)
    value = deepcopy(value)
    value.pop("dataset_id", None)
    value.pop("created_at", None)
    value["statistics"] = {"normalization": value["normalization"], "target_normalization": value["target_normalization"],
                           "measured_by_split": value["measured_by_split"],
                           "prefix_count": value["prefix_count"], "ranking_pair_count": value["ranking_pair_count"],
                           "expensive_label_count": value["expensive_label_count"], "full_native_calls": value["full_native_calls"]}
    directory = planner.run_directory / "dataset-manifests"
    directory.mkdir(exist_ok=True)
    path = directory / (digest(value) + ".json")
    if path.exists():
        saved = validate_dataset_manifest(json.loads(path.read_text()))
        if {key: item for key, item in saved.items() if key not in ("dataset_id", "created_at")} != value:
            raise PlannerError("DATASET_MANIFEST_MISMATCH", "Сохранённый паспорт относится к другому содержимому")
        return saved
    value["created_at"] = datetime.now(timezone.utc).isoformat()
    value["dataset_id"] = digest(value)
    validate_dataset_manifest(value)
    atomic_json(path, value)
    return value


def validate_dataset_artifacts(dataset):
    """Сопоставить заявленные hashes индексов с однозначными ссылками объекта."""
    validate_dataset_manifest(dataset.manifest)
    for role, expected in dataset.manifest["hashes"].items():
        if by_role(dataset, role).sha256 != expected:
            raise PlannerError("DATASET_ARTIFACT_MISMATCH", "Индекс не соответствует hash в manifest", role=role)
