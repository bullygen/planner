"""Training §42 и PDF §19.1: файловое представление выбранной версии проекта.

project.json остаётся сериализацией MSB. Конфигурации читаемы как JSON, большие
индексы/телеметрия/веса остаются в общем CAS и представлены ArtifactRef.
Пути определяются содержимым; новые версии не меняют прежние файлы/статусы.
"""

import os
import shutil
import tempfile
from pathlib import Path
from typing import ClassVar

from mission_planner.domain import ArtifactRef, DataProduct, DatasetManifest
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, read_json, require_storage
from mission_planner.plugins.training.graph_transformer.workflow.project import FORMAT, _select, read_project
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import (
    atomic_json,
    digest,
    file_digest,
    fsync_directory,
    safe_path,
)

DIRECTORIES = ('configs/scenario_generators', 'configs/teachers', 'configs/soap', 'configs/simulators',
    'configs/science', 'configs/training', 'configs/training_projects', 'pipelines', 'datasets',
    'runs/dataset-generation', 'runs/training', 'runs/benchmark',
    'models/experimental', 'models/validated', 'models/production', 'reports')
DATASET_INDICES = {'instances-index': 'instances', 'episodes-index': 'episodes',
                   'prefix-index': 'prefix_index', 'ranking-index': 'ranking_pairs'}
GENERATION_OPERATIONS = {'dataset', 'generate_training_instances', 'solve_teacher', 'perturb_plans',
    'select_simulation_batch', 'simulate_training', 'run_science_generator', 'build_dataset',
    'collect_model_plans', 'merge_datasets', 'dataset_aggregation'}


class _Files:
    """Staging малых файлов; каждый большой blob проверяется потоковым SHA-256."""

    def __init__(self, planner, staging):
        self.planner, self.staging = planner, staging
        self.root = planner.artifact_store.project_path(planner.project.name)
        self.files, self.artifacts = {}, {}
        self.directories = set(DIRECTORIES)

    def check(self):
        """Сохранение тоже подчиняется отмене и бюджету worker."""
        if self.planner.control is not None:
            self.planner.control()

    def write(self, relative, value):
        """Канонический JSON, без копирования тяжёлых файлов в дерево представления."""
        self.check()
        path = safe_path(self.staging, relative)
        atomic_json(path, value)
        record = {'sha256': file_digest(path), 'size_bytes': path.stat().st_size}
        if relative in self.files and self.files[relative] != record:
            raise PlannerError('TRAINING_FILES_COLLISION', 'Два источника задают разные данные по одному пути', path=relative)
        self.files[relative] = record
        self.directories.update(parent.as_posix() for parent in Path(relative).parents if parent.as_posix() != '.')

    def artifact(self, reference):
        """Не читать весь JSONL, telemetry или checkpoint в память."""
        if isinstance(reference, dict):
            reference = ArtifactRef.from_dict(reference)
        key = (reference.relative_path, reference.sha256, reference.size_bytes)
        if key not in self.artifacts:
            self.check()
            path = safe_path(self.root, reference.relative_path)
            if not path.is_file() or path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
                raise PlannerError('ARTIFACT_CORRUPTED', 'Исходный artifact отсутствует или изменён', role=reference.role)
            self.artifacts[key] = reference.to_dict()
        return reference.to_dict()

    def report(self, identity, source, path):
        """Ссылка на существующие metrics/data; отсутствующие измерения не создаются."""
        self.write(f'reports/{identity}/report.ref.json', {'source_ref': source, 'path': path})

    def model(self, source, identity):
        """Папка соответствует сохранённому статусу, без автоматического promotion."""
        state = source['state'].lower() if source['type'] == 'ModelRegistryEntry' else 'experimental'
        if state not in {'experimental', 'validated', 'production', 'rejected', 'retired'}:
            raise PlannerError('TRAINING_FILES_INVALID', 'Неизвестное состояние модели')
        folder = f'models/{state}/{identity}'
        self.write(folder + '/entry.json', source)
        for ref in source.get('artifacts', []):
            if ref['role'] in {'model-weights', 'model-contract'}:
                self.write(folder + '/' + ref['role'] + '.ref.json', self.artifact(ref))

    def dataset(self, source):
        """Manifest и четыре индекса, не обходя все episodes большого датасета."""
        from mission_planner.plugins.training.graph_transformer.data.manifests import (
            validate_dataset_artifacts,
        )
        dataset = DatasetManifest.from_dict(source)
        validate_dataset_artifacts(dataset)
        saved = by_role(dataset, 'dataset-manifest')
        self.artifact(saved)
        if read_json(self.planner, saved) != dataset.manifest:
            raise PlannerError('DATASET_MANIFEST_MISMATCH', 'DatasetManifest отличается от сохранённого JSON')
        folder = f'datasets/{dataset.manifest["dataset_id"]}'
        self.write(folder + '/manifest.json', dataset.manifest)
        for role, subdirectory in DATASET_INDICES.items():
            self.write(folder + '/' + subdirectory + '/index.ref.json', self.artifact(by_role(dataset, role)))
        self.write(folder + '/artifacts/references.json', [self.artifact(ref) for ref in dataset.artifacts])

    def binding(self, role, binding):
        """Предметные настройки выбирает автор binding, без веток по прибору."""
        self.check()
        reference = self.artifact(binding['source_ref'])
        source = read_json(self.planner, reference)
        if source.get('name') != binding['name'] or source.get('type') != binding['entity_type']:
            raise PlannerError('TRAINING_FILES_INVALID', 'Исходный JSON не соответствует паспорту ссылки')
        identity = reference['sha256']
        value = _select(source, binding['path'])
        configuration_folders = {'ScenarioGeneratorConfig': 'scenario_generators', 'TeacherEngineConfig': 'teachers',
            'SimulatorConfig': binding.get('namespace', 'simulators'), 'L4Config': 'science', 'TrainingConfig': 'training'}
        if role in configuration_folders:
            self.write(f'configs/{configuration_folders[role]}/{digest(value)}.json', value)
        elif role == 'DatasetManifest':
            self.dataset(source)
        elif role == 'TrainingRun':
            self.write(f'configs/training/{digest(source["config"])}.json', source['config'])
            self.write(f'runs/training/{identity}/run.ref.json', reference)
            self.report(identity, reference, ['metrics'])
            pipeline = source.get('provenance', {}).get('training_result_context', {}).get('pipeline')
            if pipeline is not None:
                self.write(f'pipelines/{digest(pipeline)}.json', pipeline)
            for ref in source.get('artifacts', []):
                if ref['role'] == 'training-result':
                    self.write(f'reports/{identity}/training-result.ref.json', self.artifact(ref))
        elif role == 'BenchmarkRun':
            self.write(f'runs/benchmark/{identity}/run.ref.json', reference)
            self.report(identity, reference, ['metrics'])
        elif role in {'ModelArtifact', 'ModelRegistryEntry'}:
            self.model(source, identity)
        elif role == 'PipelineDefinition':
            self.write(f'pipelines/{identity}.json', source['steps'])
        elif role == 'RunManifest':
            operation = source['pipeline'].get('operation')
            category = ('dataset-generation' if operation in GENERATION_OPERATIONS else
                        'training' if operation == 'train' else 'benchmark' if operation == 'benchmark' else 'other')
            self.write(f'runs/{category}/{identity}/manifest.json', source)
            # Worker request и MSB DAG различаются; сохраняем буквальный формат.
            self.write(f'pipelines/requests/{identity}.json', source['pipeline'])
            for ref in source.get('artifacts', []):
                self.write(f'runs/{category}/{identity}/{ref["sha256"]}.ref.json', self.artifact(ref))
        elif role == 'Report':
            self.report(identity, reference, ['data'])
        else:
            raise PlannerError('TRAINING_FILES_INVALID', 'Нет представления роли', role=role)

    def publish(self, composition):
        """Проверить коллизии/квоту до commit; полный manifest публикуется последним."""
        value = {'schema_version': 'planner-training-project-files-1.0',
            'composition_revision': composition['revision_id'], 'source_project_id': composition['source_project_id'],
            'artifact_root': 'project', 'project_file': 'project.json',
            'directories': sorted(self.directories), 'files': dict(sorted(self.files.items()))}
        value['layout_id'] = digest(value)
        marker = f'configs/training_projects/{value["layout_id"]}.json'
        self.write(marker, value)
        for directory in self.directories:
            path = safe_path(self.root, directory)
            if path.exists() and not path.is_dir():
                raise PlannerError('TRAINING_FILES_COLLISION', 'На месте каталога находится файл', path=directory)
        for relative, expected in self.files.items():
            path = safe_path(self.root, relative)
            if path.exists():
                if (not path.is_file() or path.stat().st_size != expected['size_bytes']
                        or file_digest(path) != expected['sha256']):
                    raise PlannerError('TRAINING_FILES_COLLISION', 'Существующая версия изменена; она не будет перезаписана', path=relative)
                safe_path(self.staging, relative).unlink()
        # Уже существующие файлы удалены из staging. Остальные будут перенесены,
        # поэтому quota учитывает их один раз, а также отдельную CAS-копию manifest.
        self.planner.artifact_store.check_quota(self.root, 0)
        marker_source = safe_path(self.staging, marker)
        if not marker_source.exists():
            marker_source = safe_path(self.root, marker)
        reference = self.planner.artifact_store.put_artifact_file(self.planner.project.name,
            marker_source, role='training-project-files', media_type='application/json')
        for directory in sorted(self.directories, key=lambda item: (len(Path(item).parts), item)):
            safe_path(self.root, directory).mkdir(parents=True, exist_ok=True)
        # Закрепить также directory entries пустых/вложенных каталогов.
        directories = {self.root}
        for directory in self.directories:
            current = safe_path(self.root, directory)
            while current != self.root:
                directories.add(current)
                current = current.parent
        for directory in sorted(directories, key=lambda item: len(item.parts), reverse=True):
            fsync_directory(directory)
        for relative in [*(key for key in self.files if key != marker), marker]:
            self.check()
            source = safe_path(self.staging, relative)
            if source.exists():
                destination = safe_path(self.root, relative)
                os.replace(source, destination)
                fsync_directory(destination.parent)
        return DataProduct(name='training-project-files', format_id=value['schema_version'],
            data={'layout_id': value['layout_id'], 'composition_revision': value['composition_revision'],
                  'manifest_path': marker, 'file_count': len(value['files']), 'directories': value['directories']},
            artifacts={'manifest': reference}, provenance={'composition_revision': value['composition_revision']})


def materialize_project(planner, product):
    """Создать файловую структуру в ProjectStore; не менять текущие MSB входы.

    Полное сохранение project.json выполняет обычный commit worker либо явный
    ProjectStore.save при работе из Python. Повтор не заменяет существующие файлы.
    """
    require_storage(planner)
    composition = read_project(planner, product)
    with planner.artifact_store.lock(planner.project.name) as root:
        staging = Path(tempfile.mkdtemp(prefix='training-files-', dir=safe_path(root, 'tmp')))
        try:
            writer = _Files(planner, staging)
            for role, bindings in composition['bindings'].items():
                for binding in bindings:
                    writer.binding(role, binding)
            return writer.publish(composition)
        finally:
            shutil.rmtree(staging)


class SaveTrainingFiles(ScenarioTask):
    """Создать файловую структуру учебного проекта."""

    TASK = 'training_project_files'
    PARAMETERS_SCHEMA = object_schema(error_code='TRAINING_FILES_INVALID')
    RESULT_TYPES = (DataProduct,)
    EXECUTION_KIND = 'trainer'
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        """Структура строится из выбранной immutable revision, без current settings."""
        if attributes:
            raise PlannerError('TRAINING_FILES_INVALID', 'Аргументы не требуются: используется выбранный состав')
        return self.keep(materialize_project(self.planner, obj))
