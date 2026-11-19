"""Общие MSB-контракты проверяются на вымышленном приборе, без научных расчётов."""

import ast
from pathlib import Path


def serialized_condition_group(path, tree, node):
    """Точное исключение для сохранённой категории условий, не имени модели.

    Существующие программы используют ключ spacecraft в фиксированной группе.
    Он не выбирает сценарий или вычислитель; любое его использование вне
    объявления GROUPS по-прежнему запрещено в общей предметной модели.
    """
    return (path.name == 'observation_conditions.py' and node.value == 'spacecraft'
            and any(isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name)
                    and statement.targets[0].id == 'GROUPS' and isinstance(statement.value, ast.Tuple)
                    and node in statement.value.elts for statement in tree.body))


def test_scenario_vocabulary_stays_outside_common_application():
    """Новый прибор не требует новой ветки Python/HTTP/JS в общей части."""
    root = Path(__file__).parents[3] / 'src/planner'
    vocabulary = {'antennaarray', 'spacecraft', 'svlbi', 'station_id', 'antenna_execution', 'spectral_survey'}
    for folder in ('domain', 'operations', 'app', 'adapters', 'storage', 'security', 'ports'):
        for path in (root / folder).rglob('*.py'):
            tree = ast.parse(path.read_text())
            for item in ast.walk(tree):
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    if serialized_condition_group(path, tree, item):
                        continue
                    assert item.value not in vocabulary, path
                if isinstance(item, ast.ImportFrom):
                    assert not any(name in (item.module or '') for name in ('physics.antenna', 'physics.icrf', 'plugins.twin.soap_adapter')), path
    for path in (root / 'ui').glob('*'):
        if path.suffix in {'.js', '.html', '.css'}:
            assert not any(word in path.read_text() for word in vocabulary), path
    assert {p.name for p in (root / 'plugins').iterdir() if p.is_dir() and p.name != '__pycache__'} == {'outer', 'scheduler', 'twin', 'science', 'training', 'experiment'}
