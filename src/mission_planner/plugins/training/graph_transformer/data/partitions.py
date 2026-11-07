"""Training §23: принадлежность входов/episodes разбиениям, без вычисления физики.

SQLite хранит ID и hashes вместо растущих Python словарей. Равенство физического
входа обнаруживает точный повтор, но не доказывает независимость разных families.
"""

import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

from mission_planner.domain import ExperimentIntent
from mission_planner.errors import PlannerError

SPLITS = ('train', 'validation', 'test', 'ood_test')


class PartitionIndex:
    """Проверенные immutable входы одного набора, с индексами по ID/family/hash."""

    def __init__(self, connection):
        self.connection = connection
        connection.execute('PRAGMA cache_size=-2048')
        connection.execute('PRAGMA temp_store=FILE')
        connection.execute('CREATE TABLE partition_inputs (id TEXT PRIMARY KEY, family TEXT, split TEXT, reference TEXT)')
        connection.execute('CREATE TABLE partition_families (id TEXT PRIMARY KEY, split TEXT)')
        connection.execute('CREATE TABLE partition_physics (id TEXT PRIMARY KEY, split TEXT)')

    def add(self, row, instance):
        """Index и сохранённый instance обязаны совпасть до использования labels."""
        from mission_planner.plugins.training.graph_transformer.data.production import physical_identity
        identity, family, split = row.get('instance_id'), row.get('family_id'), row.get('split')
        if (not isinstance(identity, str) or not identity or not isinstance(family, str) or not family or split not in SPLITS
                or instance.get('instance_id') != identity or instance.get('instance_family_id') != family
                or instance.get('split') != split):
            raise PlannerError('TRAINING_SPLIT_INVALID', 'Index и instance расходятся по ID/family/split')
        physical = physical_identity(ExperimentIntent.from_dict(instance['intent']))
        for table, key in (('partition_families', family), ('partition_physics', physical)):
            previous = self.connection.execute(f'SELECT split FROM {table} WHERE id=?', (key,)).fetchone()
            if previous and previous[0] != split:
                raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'Семейство или одинаковый физический вход пересекает splits')
            self.connection.execute(f'INSERT OR IGNORE INTO {table} VALUES (?,?)', (key, split))
        try:
            self.connection.execute('INSERT INTO partition_inputs VALUES (?,?,?,?)',
                                    (identity, family, split, row['reference']['sha256']))
        except sqlite3.IntegrityError as error:
            raise PlannerError('TRAINING_INSTANCE_DUPLICATE', 'Повтор instance_id в наборе') from error

    def check_episode(self, row, episode):
        """Все restarts/perturbations/prefixes наследуют family/split исходного input."""
        expected = self.connection.execute('SELECT family,split,reference FROM partition_inputs WHERE id=?',
                                           (row.get('instance_id'),)).fetchone()
        if (not expected or episode.get('instance_id') != row.get('instance_id')
                or episode.get('episode_id') != row.get('plan_id')
                or episode.get('family_id') != expected[0] or episode.get('split') != expected[1]
                or row.get('split') != expected[1] or row.get('family_id') != expected[0]
                or episode.get('instance_ref', {}).get('sha256') != expected[2]):
            raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'Episode/plan относится к другой family, split или версии input')

    def families(self):
        """Малый обязательный manifest mapping; ID каждого instance здесь не копируется."""
        return dict(self.connection.execute('SELECT id,split FROM partition_families ORDER BY id'))


@contextmanager
def partition_index(planner):
    """Ограниченный page cache и удаление временной базы при успехе/ошибке."""
    from mission_planner.plugins.training.core.storage import require_storage
    require_storage(planner)
    file = tempfile.NamedTemporaryFile(prefix='training-partitions-', suffix='.sqlite', dir=planner.run_directory, delete=False)
    path = Path(file.name)
    file.close()
    connection = sqlite3.connect(path)
    try:
        yield PartitionIndex(connection)
    finally:
        connection.close()
        path.unlink(missing_ok=True)


def require_training_splits(manifest):
    """Полное обучение требует отдельные validation, test и OOD наряду с train."""
    missing = [split for split in SPLITS if not manifest['splits'].get(split)]
    if missing:
        raise PlannerError('TRAINING_SPLIT_EMPTY', 'Для обучения нужны все четыре непустых split', missing=missing)


def training_rows(planner, dataset, split, *, ranking=False):
    """Только лёгкие ссылки; shuffle buffer не удерживает bodies episodes."""
    from mission_planner.plugins.training.core.storage import by_role, iter_records
    if split not in ('train', 'validation'):
        raise PlannerError('TRAINING_HOLDOUT_FORBIDDEN', 'Test/OOD нельзя использовать в обучающей эпохе')
    for row in iter_records(planner, by_role(dataset, 'ranking-index' if ranking else 'episodes-index')):
        if row.get('split') not in SPLITS:
            raise PlannerError('TRAINING_SPLIT_INVALID', 'Неизвестный split в индексе обучения')
        if row['split'] == split:
            yield row


def require_episode_split(episode, split, *, episode_id, instance_id, families):
    """Сверить загруженную запись после shuffle, до вызова сети/вычисления loss."""
    if (split not in ('train', 'validation') or episode.get('split') != split
            or episode.get('episode_id') != episode_id or episode.get('instance_id') != instance_id
            or families.get(episode.get('family_id')) != split):
        raise PlannerError('TRAINING_SPLIT_LEAKAGE', 'Учебная запись принадлежит другому split/family/input')
