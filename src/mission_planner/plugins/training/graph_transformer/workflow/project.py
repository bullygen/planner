"""Training §41: версионируемый состав учебного проекта через общий DataProduct.

Снимок связывает конкретные конфигурации и результаты, а не «последние» имена.
Никаких физических полей прибора или новых MSB сущностей здесь нет: часть JSON
выбирается явным путём, файлы модели — по роли immutable ArtifactRef.
"""

import json
import re
from copy import deepcopy
from importlib.resources import files
from typing import ClassVar

from jsonschema import Draft202012Validator

from mission_planner.domain import ArtifactRef, DataProduct
from mission_planner.domain.content import content_identity
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json, read_json
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest, file_digest, safe_path

FORMAT = 'planner-training-project-1.0'
REQUIRED_ROLES = ('ScenarioGeneratorConfig', 'TeacherEngineConfig', 'SimulatorConfig', 'L4Config',
                  'DatasetManifest', 'TrainingRun', 'ModelArtifact', 'BenchmarkRun', 'ModelRegistryEntry')
ROLES = (*REQUIRED_ROLES, 'TrainingConfig', 'PipelineDefinition', 'RunManifest', 'Report')
RESULT_TYPES = {'DatasetManifest', 'TrainingRun', 'BenchmarkRun', 'ModelRegistryEntry', 'PipelineDefinition', 'RunManifest'}
CONFIG_TYPES = {'ScenarioGeneratorConfig', 'ExperimentIntent', 'ScenarioSnapshot',
                'PipelineDefinition', 'DataProduct', 'TrainingRun'}


def project_schema():
    """Схема учебного состава поставляется плагином вместе с wheel."""
    return json.loads(files(__package__).joinpath('schemas/training-project-1.0.json').read_text())


def _select(value, path):
    """Только буквальные ключи JSON и индексы списков; никакого исполнения кода."""
    try:
        for part in path:
            if isinstance(value, dict) and isinstance(part, str) or isinstance(value, list) and type(part) is int and 0 <= part < len(value):
                value = value[part]
            else:
                raise KeyError(part)
    except KeyError as error:
        raise PlannerError('TRAINING_PROJECT_PATH_INVALID', 'Путь отсутствует в выбранной версии объекта', path=path) from error
    return value


def validate_project(value):
    """Структура и SHA-256 состава; это не допуск модели и не проверка физики."""
    errors = list(Draft202012Validator(project_schema()).iter_errors(value))
    if errors or 'payload_refs' in value:
        raise PlannerError('TRAINING_PROJECT_INVALID', 'Неверный состав TrainingProject',
                           paths=[list(error.absolute_path) for error in errors])
    if digest({key: item for key, item in value.items() if key != 'revision_id'}) != value['revision_id']:
        raise PlannerError('TRAINING_PROJECT_CHANGED', 'Содержание TrainingProject не соответствует revision_id')
    for role, rows in value['bindings'].items():
        for row in rows:
            _namespace(role, row.get('namespace'))
            if row['source_ref']['role'] != 'training-project-source':
                raise PlannerError('TRAINING_PROJECT_INVALID', 'Неверная роль исходного JSON')
            if role in RESULT_TYPES:
                valid = row['entity_type'] == role and not row['path'] and row['artifact_ref'] is None
            elif role == 'ModelArtifact':
                valid = (row['entity_type'] in {'TrainingRun', 'ModelRegistryEntry'} and not row['path']
                    and row['artifact_ref'] is not None and row['artifact_ref']['role'] in {'model-weights', 'model-contract'})
            elif role == 'Report':
                valid = row['entity_type'] == 'DataProduct' and not row['path'] and row['artifact_ref'] is None
            else:
                valid = row['entity_type'] in CONFIG_TYPES and row['artifact_ref'] is None
            if not valid:
                raise PlannerError('TRAINING_PROJECT_INVALID', 'Ссылка не соответствует роли состава', role=role)
    return value


def _namespace(role, value):
    """Необязательная папка формата симулятора; без распознавания физики по JSON."""
    if value is not None and (role != 'SimulatorConfig' or not isinstance(value, str)
            or not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', value)
            or value in {'scenario_generators', 'teachers', 'training', 'training_projects', 'science'}):
        raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'namespace задаёт отдельную папку конфигурации симулятора')


def _source(planner, selector, role, snapshots):
    """Разрешить имя в открытом MSB проекте; не подставлять текущую конфигурацию."""
    if (not isinstance(selector, dict) or set(selector) - {'name', 'path', 'artifact_role', 'namespace'}
            or not isinstance(selector.get('name'), str) or not selector['name']):
        raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Нужны name и необязательный path либо artifact_role')
    _namespace(role, selector.get('namespace'))
    try:
        entity = planner.project.get_item(selector['name'])
    except (KeyError, ValueError) as error:
        raise PlannerError('TRAINING_PROJECT_SOURCE_MISSING', 'Объект состава отсутствует в проекте', name=selector['name']) from error
    path = selector.get('path', [])
    if not isinstance(path, list) or any(not isinstance(part, str) and (type(part) is not int or part < 0) for part in path):
        raise PlannerError('TRAINING_PROJECT_PATH_INVALID', 'path — список ключей JSON и неотрицательных индексов')
    kind = type(entity).__name__
    if role in RESULT_TYPES:
        if kind != role or path or 'artifact_role' in selector:
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Результат должен ссылаться на целый объект своего типа', role=role)
    elif role == 'ModelArtifact':
        if kind not in {'TrainingRun', 'ModelRegistryEntry'} or path or selector.get('artifact_role') not in {'model-weights', 'model-contract'}:
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'ModelArtifact выбирает model-weights или model-contract сохранённой модели')
    elif role == 'Report':
        if kind != 'DataProduct' or path or 'artifact_role' in selector:
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Report выбирает целый DataProduct отчёта')
    elif kind not in CONFIG_TYPES or 'artifact_role' in selector:
        raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Конфигурация выбирается из исходного объекта или TrainingRun')
    if entity.name not in snapshots:
        snapshots[entity.name] = entity.to_dict()
    value = snapshots[entity.name]
    selected = _select(value, path)
    if not isinstance(selected, dict):
        raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Выбранная конфигурация должна быть JSON объектом')
    artifact = None
    if role == 'ModelArtifact':
        artifact = by_role(entity, selector['artifact_role'])
        location = safe_path(planner.artifact_store.project_path(planner.project.name), artifact.relative_path)
        if location.stat().st_size != artifact.size_bytes or file_digest(location) != artifact.sha256:
            raise PlannerError('ARTIFACT_CORRUPTED', 'Файл модели изменён')
    return entity, value, list(path), artifact, selector.get('namespace')


def build_project(planner, bindings, *, parent=None):
    """Сохранить immutable состав из явных ссылок, не меняя исходные runs.

    Отсутствующие роли имеют пустой список: новый проект может ещё не иметь
    датасета/модели. Это не означает, что соответствующий этап выполнен.
    Все входы проверяются до публикации; project получает результат только
    после успешного создания полного manifest.
    """
    from mission_planner.plugins.training.core.storage import require_storage
    require_storage(planner)
    if not isinstance(bindings, dict) or set(bindings) - set(ROLES):
        raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Неизвестная роль учебного проекта')
    prepared, source_data = {}, {}
    for role in ROLES:
        selectors = bindings.get(role, [])
        if not isinstance(selectors, list):
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Для каждой роли нужен список ссылок', role=role)
        if len({digest(selector) for selector in selectors}) != len(selectors):
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Повторная ссылка в одной роли', role=role)
        prepared[role] = [_source(planner, selector, role, source_data) for selector in selectors]
    parent_reference = None
    if parent is not None:
        if not isinstance(parent, DataProduct) or parent.format_id != FORMAT:
            raise PlannerError('TRAINING_PROJECT_PARENT_INVALID', 'Родитель должен быть сохранённым TrainingProject')
        parent_value = read_project(planner, parent)
        parent_reference = {'revision_id': parent_value['revision_id'], 'manifest_ref': parent.artifacts['manifest'].to_dict()}
    value = {'schema_version': FORMAT, 'content_fields': ['bindings'], 'source_project_id': planner.project.name,
             'parent': parent_reference, 'bindings': {role: [] for role in ROLES}}
    artifacts = {}
    snapshots = {}
    for role, sources in prepared.items():
        for entity, data, path, artifact, namespace in sources:
            fingerprint = entity.fingerprint()
            if entity.name not in snapshots:
                reference = publish_json(planner, 'training-project-source', data)
                snapshots[entity.name] = reference
                artifacts['source-' + reference.sha256] = reference
            reference = snapshots[entity.name]
            binding = {'name': entity.name, 'entity_type': type(entity).__name__,
                'fingerprint': fingerprint, 'source_ref': reference.to_dict(), 'path': path,
                'artifact_ref': artifact.to_dict() if artifact is not None else None}
            if namespace is not None:
                binding['namespace'] = namespace
            value['bindings'][role].append(binding)
            if artifact is not None:
                artifacts['model-' + artifact.sha256] = artifact
    value['revision_id'] = digest(value)
    validate_project(value)
    artifacts['manifest'] = publish_json(planner, 'training-project-manifest', value)
    if parent is not None:
        artifacts['parent'] = parent.artifacts['manifest']
    return DataProduct(name='training-project', format_id=FORMAT, data=value, data_schema=project_schema(),
                       artifacts=artifacts, provenance={'revision_id': value['revision_id']})


def read_project(planner, product):
    """Читать сохранённый состав, а не одноимённые объекты текущего проекта."""
    if not isinstance(product, DataProduct) or product.format_id != FORMAT or 'manifest' not in product.artifacts:
        raise PlannerError('TRAINING_PROJECT_INVALID', 'Нужен TrainingProject с manifest artifact')
    value = validate_project(read_json(planner, product.artifacts['manifest']))
    # Большой bindings может быть вынесен общей границей payload.
    if content_identity(product.data) != content_identity(value):
        raise PlannerError('TRAINING_PROJECT_CHANGED', 'Показанный состав отличается от сохранённого manifest')
    return value


def read_binding(planner, product, role, index=0):
    """Восстановить выбранную версию JSON или ArtifactRef без загрузки весов/телеметрии."""
    value = read_project(planner, product)
    if type(index) is not int or index < 0:
        raise PlannerError('TRAINING_PROJECT_BINDING_MISSING', 'Нужен неотрицательный номер ссылки', role=role)
    try:
        binding = value['bindings'][role][index]
    except (KeyError, IndexError, TypeError) as error:
        raise PlannerError('TRAINING_PROJECT_BINDING_MISSING', 'В составе нет выбранной ссылки', role=role) from error
    if binding['artifact_ref'] is not None:
        return ArtifactRef.from_dict(binding['artifact_ref'])
    return deepcopy(_select(read_json(planner, binding['source_ref']), binding['path']))


class SaveTrainingProject(ScenarioTask):
    """Сохранить состав учебного проекта."""

    TASK = 'training_project'
    PARAMETERS_SCHEMA = object_schema({'bindings': {'type': 'object'}}, error_code='TRAINING_PROJECT_BINDING_INVALID')
    PARAMETER_VARIANTS: ClassVar = {'DataProduct': object_schema({'bindings': {'type': 'object'}}, required=('bindings',),
        error_code='TRAINING_PROJECT_BINDING_INVALID')}
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (FORMAT,)
    EXECUTION_KIND = 'trainer'
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def _save(self, attributes, *, defaults=None, parent=None):
        if set(attributes) - {'bindings'}:
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Допустим только параметр bindings')
        return self.keep(build_project(self.planner, attributes.get('bindings', defaults or {}), parent=parent))

    def run_missionproject(self, obj, attributes):
        """Начальный состав из явно выбранных объектов открытого проекта."""
        return self._save(attributes)

    def run_scenariogeneratorconfig(self, obj, attributes):
        """Начальный состав с исходным генератором и его teacher settings."""
        return self._save(attributes, defaults={'ScenarioGeneratorConfig': [{'name': obj.name}],
            'TeacherEngineConfig': [{'name': obj.name, 'path': ['config', 'teacher']}]})

    def run_dataproduct(self, obj, attributes):
        """Новая revision с явным родителем; старый состав и runs сохраняются."""
        if 'bindings' not in attributes:
            raise PlannerError('TRAINING_PROJECT_BINDING_INVALID', 'Для новой revision укажите полный bindings')
        return self._save(attributes, parent=obj)
