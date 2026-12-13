"""Внешняя архитектура: обучение, сохраняемые состояния и проверяемое применение.

Численная модель и формат её весов принадлежат установленной библиотеке.
Ядро проверяет происхождение и файлы, не десериализует чужую модель.
"""
import fcntl
import json
import re
import shutil
from contextlib import contextmanager
from copy import copy, deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from planner.runtime.engines.function_context import Context, FunctionEngine, _parameters, module_settings
from planner.domain import ArtifactRef, DataProduct, ExperimentIntent, ModelRegistryEntry, ScheduleCandidate, TrainingRun
from planner.errors import PlannerError
from planner.plugins.training.core.storage import by_role, publish_json, read_json, require_storage
from planner.storage.local_project_store import atomic_json, digest, file_digest, safe_path

FORMAT = 'external-training-1.0'
FILE_ROLE = 'external-state:'
STATE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')


def is_external(value):
    """Различить запись внешней модели и встроенный Transformer без импорта torch."""
    if isinstance(value, TrainingRun):
        return bool(value.config.get('external_module'))
    return isinstance(value, ModelRegistryEntry) and value.contract.get('schema_version') == FORMAT


def _file(planner, reference, destination=None):
    path = safe_path(planner.artifact_store.project_path(planner.project.name), reference.relative_path)
    if not path.is_file() or path.stat().st_size != reference.size_bytes:
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Файл модели изменён или отсутствует')
    if destination is not None:
        shutil.copyfile(path, destination)
        path = destination
    if file_digest(path) != reference.sha256:
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Файл модели изменён или отсутствует')
    return path


def verified_model(planner, value, engine, *, complete=True, directory=None, for_prediction=False):
    """Проверить запись, контракт и все файлы до вызова загрузчика библиотеки."""
    if isinstance(value, str):
        value = planner.project.get_item(value)
    if not is_external(value) or (complete and isinstance(value, TrainingRun) and value.state != 'COMPLETE'):
        raise PlannerError('EXTERNAL_MODEL_REQUIRED', 'Нужна завершённая внешняя модель')
    if isinstance(value, ModelRegistryEntry) and value.state in {'RETIRED', 'REJECTED'}:
        raise PlannerError('EXTERNAL_MODEL_RETIRED', 'Модель исключена из применения')
    contract = read_json(planner, by_role(value, 'external-contract'))
    if (contract.get('schema_version') != FORMAT or contract.get('module') != engine.spec.plugin_id
            or contract.get('implementation') != engine.spec.implementation_digest and not (
                for_prediction and complete and engine.reads_weights(contract.get('implementation')))):
        raise PlannerError('EXTERNAL_MODEL_INCOMPATIBLE', 'Нужен тот же модуль и его реализация')
    if (contract.get('state') not in {'PARTIAL', 'COMPLETE'}
            or (complete and contract['state'] != 'COMPLETE')
            or type(contract.get('steps')) is not int or contract['steps'] < 0
            or not isinstance(contract.get('metadata'), dict)):
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Неверное состояние сохранённого обучения')
    if isinstance(value, TrainingRun) and (
            value.state != contract['state'] or value.metrics != {'steps': contract['steps']}
            or value.config != {'external_module': contract['module'], 'parameters': contract['parameters']}):
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Запись обучения не соответствует паспорту')
    if isinstance(value, ModelRegistryEntry) and contract != value.contract:
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Паспорт модели изменён')
    if 'training_data' in contract:
        data_ref=by_role(value,'external-training-data')
        if data_ref.to_dict()!=contract['training_data']:
            raise PlannerError('EXTERNAL_MODEL_CORRUPTED','Ссылка на обучающий набор изменилась')
        _file(planner,data_ref)
    if 'initial_model_contract' in contract:
        parent=contract['initial_model_contract']
        if isinstance(value,TrainingRun) and value.to_dict()['provenance'].get('initial_model_contract')!=parent:
            raise PlannerError('EXTERNAL_MODEL_CORRUPTED','Родительский контракт не совпадает с записью обучения')
        _file(planner,ArtifactRef.from_dict(parent))
    files = {ref.role[len(FILE_ROLE):]: ref for ref in value.artifacts if ref.role.startswith(FILE_ROLE)}
    if (not files or len(files) != sum(ref.role.startswith(FILE_ROLE) for ref in value.artifacts)
            or {key: ref.to_dict() for key, ref in files.items()} != contract.get('files')):
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Набор файлов не соответствует паспорту')
    if directory is not None:
        directory.mkdir(exist_ok=True)
    paths = {}
    for name, reference in files.items():
        if not STATE_NAME.fullmatch(name):
            raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Недопустимое имя файла модели')
        paths[name] = _file(planner, reference, directory / name if directory is not None else None)
    source = read_json(planner, by_role(value, 'external-source'))
    if digest(source) != contract.get('source'):
        raise PlannerError('EXTERNAL_MODEL_CORRUPTED', 'Исходная учебная задача изменена')
    return value, contract, paths if directory is not None else files


@contextmanager
def _training_lock(directory):
    """Одна запись продолжения на точную учебную задачу, без ожидания другого job."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'writer.lock').open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PlannerError('EXTERNAL_TRAINING_BUSY', 'Эта учебная задача уже выполняется') from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


class TrainingContext(Context):
    """Обычный context и сохраняемые файлы внешней модели.

    files/metadata/steps относятся к последней подтверждённой точке продолжения.
    Библиотека сама сохраняет optimizer и RNG, если они нужны для продолжения.
    """

    def __init__(self, engine, source, operation, *, planner, directory, parameters,
                 checkpoint_path=None, previous=None, training_data=None, initial=None, request=None):
        super().__init__(engine, source, operation, parameters=parameters)
        self.planner, self.directory = planner, Path(directory)
        self.files, self.metadata, self.steps = {}, {}, 0
        self._checkpoint_path, self._last = checkpoint_path, None
        self._source = source.to_dict()
        self._parameters = digest(self.parameters)
        self._identity = request
        self.training_data = training_data.clone() if training_data is not None else None
        self._data_hash = training_data.fingerprint() if training_data is not None else None
        self.initial_files, self.initial_metadata, self._initial_ref = {}, {}, None
        if initial is not None:
            parent, contract, self.initial_files = initial
            self._initial_ref = by_role(parent, 'external-contract')
            self.initial_metadata = deepcopy(contract['metadata'])
        if previous is not None:
            _, contract, self.files = previous
            self.metadata, self.steps = deepcopy(contract['metadata']), contract['steps']

    def evaluate(self, candidate):
        """Награда берётся из действительного L2–L4; не строить фиктивную физику Gym."""
        self.check()
        if not isinstance(candidate, ExperimentIntent):
            raise PlannerError('EXTERNAL_CANDIDATE_INVALID', 'Нужен ExperimentIntent')
        if candidate.scenario.scenario not in self.engine.spec.scenarios:
            raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Модуль не поддерживает этот сценарий')
        result = self.planner.evaluate(candidate.clone())
        self.check()
        return result

    def check_training_inputs(self):
        if self.source.to_dict() != self._source:
            raise PlannerError('EXTERNAL_SOURCE_CHANGED', 'Функция обучения изменила исходную задачу')
        if digest(self.parameters) != self._parameters:
            raise PlannerError('EXTERNAL_SOURCE_CHANGED', 'Функция обучения изменила параметры модуля')
        if self._data_hash is not None and self.training_data.fingerprint() != self._data_hash:
            raise PlannerError('EXTERNAL_SOURCE_CHANGED','Функция обучения изменила закреплённый датасет')

    def _record(self, files, metadata, steps, state):
        if self.operation != 'train':
            raise PlannerError('EXTERNAL_MODEL_READ_ONLY', 'При применении веса не публикуются')
        self.check_training_inputs()
        if type(steps) is not int or steps < self.steps or not isinstance(metadata, dict) or not files:
            raise PlannerError('EXTERNAL_MODEL_INVALID', 'Нужны файлы, metadata и неубывающее число шагов')
        try:
            json.dumps(metadata, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise PlannerError('EXTERNAL_MODEL_INVALID', 'Описание модели должно быть конечным JSON') from error
        references = []
        for name, filename in files.items():
            path = Path(filename).resolve()
            if (not isinstance(name, str) or not STATE_NAME.fullmatch(name)
                    or not path.is_relative_to(self.directory.resolve()) or not path.is_file()
                    or path.suffix.lower() in {'.py', '.pyc', '.so', '.sh', '.exe', '.dll'}):
                raise PlannerError('EXTERNAL_MODEL_FILE_INVALID', 'Нужны файлы данных внутри context.directory')
            references.append(self.planner.artifact_store.put_artifact_file(
                self.planner.project.name, path, role=FILE_ROLE + name, media_type='application/octet-stream'))
        source = publish_json(self.planner, 'external-source', self._source)
        contract = {'schema_version': FORMAT, 'module': self.engine.spec.plugin_id,
            'implementation': self.engine.spec.implementation_digest, 'request': self._identity,
            'source': digest(self._source), 'parameters': self.parameters, 'seed': self.seed,
            'scenario': self.scenario.scenario, 'state': state, 'steps': steps, 'metadata': deepcopy(metadata),
            'files': {ref.role[len(FILE_ROLE):]: ref.to_dict() for ref in references}}
        if self.training_data is not None:
            data = publish_json(self.planner,'external-training-data',self.training_data.to_dict())
            contract['training_data'] = data.to_dict()
            references.append(data)
        if self._initial_ref is not None:
            contract['initial_model_contract'] = self._initial_ref.to_dict()
        manifest = publish_json(self.planner, 'external-contract', contract)
        result = TrainingRun(name='external-training-' + digest([contract, state])[:20], state=state,
            config={'external_module': self.engine.spec.plugin_id, 'parameters': self.parameters},
            metrics={'steps': steps}, artifacts=[*references, manifest, source],
            provenance={'external_training': FORMAT, 'request': self._identity,
                        **({'initial_model_contract':self._initial_ref.to_dict()} if self._initial_ref is not None else {})})
        if state == 'PARTIAL':
            atomic_json(self._checkpoint_path, result.to_dict())
        self._last = result.to_dict()
        self.steps = steps
        if self.planner.progress is not None:
            self.planner.progress({'stage': 'external-training', 'steps': steps, 'state': state})
        return result

    def checkpoint(self, files, *, metadata, steps):
        """Атомарно сохранить завершённый шаг; resume=True читает эту запись после отмены."""
        return self._record(files, metadata, steps, 'PARTIAL')

    def model(self, files, *, metadata, steps):
        """Опубликовать законченные веса. Это не научный или production-допуск."""
        return self._record(files, metadata, steps, 'COMPLETE')


class FunctionTrainer(FunctionEngine):
    """Две содержательные функции train/predict; хранение и контроль задаёт ядро."""

    def reads_weights(self, implementation):
        """Only the source of a single-file provider may differ. Keep package versions and entry points."""
        if not self.module.compatible_weight_sources:
            return False
        identity = self.module.implementation()
        for source in self.module.compatible_weight_sources:
            identity['run']['source'] = identity['predict']['source'] = source
            if digest(identity) == implementation:
                return True
        return False

    def _bound(self, planner, source):
        if source.scenario.scenario not in self.spec.scenarios:
            raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Модуль не поддерживает эту задачу')
        require_storage(planner)
        engine = copy(self)
        engine.control = planner.control
        return engine

    def train(self, planner, source, *, parameters=None, resume=False, training_data=None, initial_model=None):
        engine = self._bound(planner, source)
        if type(resume) is not bool:
            raise PlannerError('EXTERNAL_RESUME_INVALID', 'resume должен быть bool')
        settings = module_settings(source.scenario, self.module.name, {} if parameters is None else parameters)
        values = _parameters(self.module.parameters, settings)
        inputs = {}
        if isinstance(training_data,str):
            training_data = planner.project.get_item(training_data)
            if training_data is None:
                raise PlannerError('EXTERNAL_DATA_REQUIRED','Датасет отсутствует в проекте')
        if training_data is not None:
            if not isinstance(training_data,DataProduct):
                raise PlannerError('EXTERNAL_DATA_REQUIRED','Выберите DataProduct с данными обучения')
            training_data = planner.materialize(training_data)
            inputs['training_data'] = training_data.fingerprint()
        with TemporaryDirectory(prefix='external-training-', dir=planner.run_directory) as scratch:
            initial = None
            if initial_model is not None:
                initial = verified_model(planner, initial_model, engine, directory=Path(scratch) / '.initial-model')
                inputs['initial_model_contract'] = by_role(initial[0], 'external-contract').sha256
            request = digest({'source': source.to_dict(), 'parameters': values, 'implementation': self.spec.to_dict(), **inputs})
            directory = planner.artifact_store.project_path(planner.project.name) / 'external-training' / request
            checkpoint = directory / 'checkpoint.json'
            with _training_lock(directory):
                previous = None
                if resume:
                    if not checkpoint.exists():
                        raise PlannerError('EXTERNAL_CHECKPOINT_MISSING', 'Для этих входов нет сохранённого шага')
                    saved = TrainingRun.from_dict(json.loads(checkpoint.read_text()))
                    complete = saved.state == 'COMPLETE'
                    previous = verified_model(planner, saved, engine, complete=complete,
                                              directory=None if complete else Path(scratch))
                    if previous[1].get('request') != request:
                        raise PlannerError('EXTERNAL_RESUME_MISMATCH', 'Продолжение требует тех же входов и параметров')
                    if complete:
                        engine.check_control()
                        return saved
                context = TrainingContext(engine, source.clone(), 'train', planner=planner, directory=scratch,
                    parameters=values, checkpoint_path=checkpoint, previous=previous, training_data=training_data,
                    initial=initial, request=request)
                context.check()
                result = self.module.run(context.source, context)
                context.check()
                context.check_training_inputs()
                if not isinstance(result, TrainingRun) or result.to_dict() != context._last or result.state != 'COMPLETE':
                    raise PlannerError('EXTERNAL_MODEL_INVALID', 'Верните результат context.model(...)')
                verified_model(planner, result, engine)
                atomic_json(checkpoint, result.to_dict())
                return result

    def propose(self, planner, source, model, *, sandbox=False):
        engine = self._bound(planner, source)
        if sandbox is not True:
            raise PlannerError('EXTERNAL_MODEL_SANDBOX_REQUIRED', 'Внешняя модель применяется с sandbox=True')
        with TemporaryDirectory(prefix='external-predict-', dir=planner.run_directory) as scratch:
            previous = verified_model(planner, model, engine, directory=Path(scratch), for_prediction=True)
            model, contract, _ = previous
            if source.scenario.scenario != contract['scenario']:
                raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Модель обучалась для другого сценария')
            context = TrainingContext(engine, source.clone(), 'predict', planner=planner, directory=scratch,
                parameters=contract['parameters'], previous=previous)
            context.check()
            candidate = self.module.predict(context.source, context)
            context.check()
            if context.source.to_dict() != source.to_dict():
                raise PlannerError('EXTERNAL_SOURCE_CHANGED', 'Функция применения изменила исходную задачу')
            if isinstance(candidate, ExperimentIntent):
                if candidate.scenario.profile.to_dict() != source.scenario.profile.to_dict():
                    raise PlannerError('EXTERNAL_PROFILE_CHANGED', 'Предложение должно использовать выбранные L2–L4')
                result = context.evaluate(candidate)
            else:
                if isinstance(candidate, (list, tuple)):
                    candidate = context.schedule(candidate)
                if (not isinstance(candidate, ScheduleCandidate)
                        or candidate.scenario.to_dict() != source.scenario.to_dict()
                        or [g.to_dict() for g in candidate.goals.get_items()] != [g.to_dict() for g in source.goals.get_items()]):
                    raise PlannerError('EXTERNAL_CANDIDATE_INVALID', 'План должен сохранять исходные цели и физические входы')
                from planner.runtime.engines.scheduling import check_candidate
                result = check_candidate(planner.registry, candidate, inputs={})
            # evaluate may have published this value already. Attribution of
            # the selected model belongs to a new version, not to that result.
            result = result.clone()
            result.provenance = {**result.provenance, 'external_model': {
                'module': self.module.name, 'model': model.name, 'sandbox': True}}
            return result


def selected_trainer(planner, source, name=None):
    """Только установленный модуль; JSON хранит имя, а не Python-путь."""
    return planner.registry.get('training', name or source.scenario.config.get('training_module', ''))
