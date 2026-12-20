"""Training §§28,44: согласованный checkpoint эпохи и выбранных весов.

Tensor-файлы записываются под новыми именами. Только атомарный progress.json
делает их действующей версией. Прерванная запись не меняет прежний checkpoint;
при чтении hashes проверяются потоково, tensor storage отображается через mmap.
Это состояние обучения, не эмуляция checkpoint физического симулятора (§32).
"""

import json
import os
import pickle
import re
import tempfile
from pathlib import Path
from uuid import uuid4

from planner.errors import PlannerError
from planner.ports.schema import finite_number
from planner.storage.local_project_store import atomic_json, file_digest, fsync_directory

SCHEMA = 'planner-training-checkpoint-1.0'
_NAME = re.compile(r'(best|resume)-[0-9]{8}-[0-9a-f]{32}\.pt')


def atomic_checkpoint(path, value):
    """Сохранить tensor/primitive state; исключение не портит прежний файл."""
    import torch
    descriptor, name = tempfile.mkstemp(prefix='.checkpoint-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            torch.save(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        fsync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _invalid(message):
    """Повреждённое состояние нельзя объявлять новым чистым запуском."""
    raise PlannerError('TRAINING_CHECKPOINT_INVALID', message)


def _reference(path):
    """Идентичность файла без копии весов/optimizer в Python bytes."""
    return {'path': path.name, 'sha256': file_digest(path), 'size_bytes': path.stat().st_size}


def _verified_file(directory, reference, kind):
    """Проверить имя, тип и hash до torch.load; ссылки за каталог запрещены."""
    if (not isinstance(reference, dict) or set(reference) != {'path', 'sha256', 'size_bytes'}
            or not isinstance(reference['path'], str) or not _NAME.fullmatch(reference['path'])
            or not reference['path'].startswith(kind + '-')
            or not isinstance(reference['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', reference['sha256'])
            or type(reference['size_bytes']) is not int or reference['size_bytes'] < 1):
        _invalid('Неверная ссылка на файл checkpoint')
    path = directory / reference['path']
    if (path.is_symlink() or not path.is_file() or path.stat().st_size != reference['size_bytes']
            or file_digest(path) != reference['sha256']):
        _invalid('Checkpoint отсутствует или не соответствует сохранённому SHA-256')
    return path


def history_selection(history, epoch_plan):
    """Вывести best только из validation завершённых эпох; при равенстве — первый.

    На границе стадии лучшим становится её первый результат: ошибки разных
    стадий не сравниваются между собой. Train/test loss не участвует в выборе.
    """
    if not isinstance(history, list) or not 1 <= len(history) <= len(epoch_plan):
        _invalid('Нужна непустая история завершённых эпох в заданном бюджете')
    best = {}
    for index, row in enumerate(history, 1):
        if (not isinstance(row, dict) or row.get('epoch') != index or type(row.get('epoch')) is not int
                or row.get('stage') != epoch_plan[index - 1]
                or not isinstance(row.get('validation'), dict) or not isinstance(row.get('train'), dict)):
            _invalid('История нарушает порядок стадий/эпох')
        loss = row['validation'].get('loss')
        if not finite_number(loss):
            _invalid('Validation loss должен быть конечным числом')
        stage = row['stage']
        if stage not in best or loss < best[stage]['loss']:
            best[stage] = {'epoch': index, 'loss': loss}
    return best, {'stage': history[-1]['stage'], **best[history[-1]['stage']]}


class EpochCheckpoints:
    """Одна подтверждённая эпоха; старые файлы удаляются только после commit."""

    def __init__(self, directory, identity, epoch_plan):
        """Контекст конкретных config/dataset/versions; не выделять tensors."""
        self.directory, self.identity, self.epoch_plan = Path(directory), identity, epoch_plan
        self.pointer = self.directory / 'progress.json'
        self.selected, self.resume_path = None, None

    def load(self):
        """Проверить обе ссылки; вернуть mmap CPU state для штатного restore API."""
        import torch
        if not self.pointer.exists() and not self.pointer.is_symlink():
            self.prune()
            return None
        if self.pointer.is_symlink():
            _invalid('progress.json не может быть символической ссылкой')
        try:
            pointer = json.loads(self.pointer.read_text())
            if not isinstance(pointer, dict) or pointer.get('schema') != SCHEMA:
                _invalid('Неизвестный формат checkpoint')
            if pointer.get('identity') != self.identity:
                raise PlannerError('TRAINING_RESUME_MISMATCH', 'Checkpoint относится к другой конфигурации/dataset/версии')
            selected = pointer['selected']
            if not isinstance(selected, dict):
                _invalid('Нет metadata выбранной validation эпохи')
            _verified_file(self.directory, selected['file'], 'best')
            resume_path = _verified_file(self.directory, pointer['resume'], 'resume')
            # Сначала CPU mmap, затем model/optimizer.load_state_dict переносят
            # нужное состояние. Не загружать вторую полную GPU модель.
            state = torch.load(resume_path, map_location='cpu', weights_only=True, mmap=True)
            if (not isinstance(state, dict) or state.get('identity') != self.identity
                    or state.get('schema') != SCHEMA):
                _invalid('Tensor checkpoint не соответствует progress.json')
            best, metadata = history_selection(state['history'], self.epoch_plan)
            if (state.get('best') != best or state.get('epoch_index') != len(state['history'])
                    or type(state.get('epoch_index')) is not int or pointer.get('epoch_index') != state['epoch_index']
                    or selected != {**metadata, 'file': selected['file']} or state.get('selected') != selected):
                _invalid('Выбранная модель не соответствует подтверждённой истории')
            if (not isinstance(state.get('model'), dict) or not isinstance(state.get('optimizer'), dict)
                    or not isinstance(state.get('rng_cpu'), torch.Tensor) or not isinstance(state.get('rng_cuda'), list)):
                _invalid('Отсутствует состояние model/optimizer/RNG')
        except PlannerError:
            raise
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, EOFError, pickle.UnpicklingError) as error:
            raise PlannerError('TRAINING_CHECKPOINT_INVALID', 'Не удалось прочитать согласованный checkpoint') from error
        self.selected, self.resume_path = selected, resume_path
        self.prune()
        return state

    def commit(self, state):
        """Записать веса и resume до атомарной публикации их общей ссылки."""
        best, metadata = history_selection(state['history'], self.epoch_plan)
        epoch = len(state['history'])
        if state.get('identity') != self.identity or state.get('epoch_index') != epoch or state.get('best', best) != best:
            _invalid('Публикуемый checkpoint противоречит истории')
        if metadata['epoch'] == epoch:
            path = self.directory / f'best-{epoch:08d}-{uuid4().hex}.pt'
            atomic_checkpoint(path, {'model': state['model'], 'stage': metadata['stage'], 'epoch': metadata['epoch']})
            selected = {**metadata, 'file': _reference(path)}
        else:
            if self.selected is None or self.selected != {**metadata, 'file': self.selected['file']}:
                _invalid('Нет подтверждённой выбранной модели прежней эпохи')
            selected = self.selected
        resume_path = self.directory / f'resume-{epoch:08d}-{uuid4().hex}.pt'
        atomic_checkpoint(resume_path, {**state, 'best': best, 'schema': SCHEMA, 'selected': selected})
        pointer = {'schema': SCHEMA, 'identity': self.identity, 'epoch_index': epoch,
                   'selected': selected, 'resume': _reference(resume_path)}
        atomic_json(self.pointer, pointer)
        self.selected, self.resume_path = selected, resume_path
        self.prune()
        return best

    def prune(self):
        """Удалить только собственные неподтверждённые/устаревшие tensor-файлы."""
        keep = ({self.selected['file']['path'], self.resume_path.name} if self.selected is not None else set())
        changed = False
        for path in self.directory.iterdir():
            # После SIGKILL finally писателя не выполняется. Эти префиксы
            # зарезервированы нашими tensor/JSON writers в каталоге identity.
            temporary = path.name.startswith(('.checkpoint-', '.writing-'))
            if temporary or (_NAME.fullmatch(path.name) and path.name not in keep):
                path.unlink()
                changed = True
        if changed:
            fsync_directory(self.directory)
