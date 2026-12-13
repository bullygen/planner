"""Локальные номера и самостоятельность примеров защищены проверкой документации."""
import pytest

from scripts.checks import documentation as rules


def example(root, name, source='def example():\n    return 1\n'):
    path = root / 'tutorials' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return path


def test_numbering_restarts_in_every_directory_including_nested_ones(tmp_path):
    for name in ('antenna/01_example.py', 'spacecraft/01_example.py', 'spacecraft/soap/01_example.py'):
        example(tmp_path, name)
    assert rules.tutorial_issues(tmp_path) == []


@pytest.mark.parametrize('names', [('01_one.py', '03_two.py'), ('01_one.py', '01_two.py'), ('example.py',)])
def test_missing_duplicate_or_absent_numbers_are_rejected(tmp_path, names):
    for name in names:
        example(tmp_path, 'antenna/' + name)
    assert rules.tutorial_issues(tmp_path)


@pytest.mark.parametrize('source', [
    "from runpy import run_path\nrun_path('02_other.py')\n",
    'from tutorials.antenna.example import configuration\n',
    'from .example import configuration\n',
    "from pathlib import Path\nconfig = Path(__file__).with_name('02_other.py').read_text()\n",
])
def test_loading_a_neighboring_tutorial_is_rejected(tmp_path, source):
    example(tmp_path, 'antenna/01_example.py', source)
    example(tmp_path, 'antenna/02_other.py')
    assert rules.tutorial_issues(tmp_path)


def test_public_library_imports_and_own_launch_command_are_allowed(tmp_path):
    path = example(tmp_path, 'spacecraft/01_example.py',
                   '"""Выполните python tutorials/spacecraft/01_example.py."""\n'
                   'from importlib.resources import files\n'
                   'from planner.domain import MissionProject\n')
    assert rules.tutorial_issues(tmp_path) == []
    path.write_text(path.read_text().replace('01_example.py', '04_example.py'))
    assert any('tutorials/spacecraft/04_example.py' in error for error in rules.tutorial_issues(tmp_path))


def test_index_distinguishes_equal_basenames_and_preserves_owner_navigation(tmp_path, monkeypatch):
    titles = {'antenna/01_example.py': 'Антенна', 'spacecraft/01_example.py': 'Аппарат',
              'spacecraft/soap/01_example.py': 'Адаптер'}
    for path in titles:
        example(tmp_path, path)
    monkeypatch.setattr(rules, 'TITLES', titles)
    docs = tmp_path / 'docs/planner'; docs.mkdir(parents=True)
    (docs / 'TUTORIALS.md').write_text('Мои ссылки\n' + rules.INDEX_START + '\nстарые таблицы\n' + rules.INDEX_END + '\nМои примечания\n')
    result = rules.tutorial_index(tmp_path)
    assert result.startswith('Мои ссылки\n' + rules.INDEX_START)
    assert result.endswith(rules.INDEX_END + '\nМои примечания\n')
    assert '[01. Антенна]' in result and '[01. Аппарат]' in result and '[01. Адаптер]' in result
    assert '### SoapAdapter' in result and '`spacecraft/soap`' in result


def test_display_cases_row_break_is_not_an_inline_math_delimiter():
    equation = '\n$$\n' + r'\dot E=\begin{cases}x,&x\ge0,\\(x-y)/\eta,&x<0.\end{cases}' + '\n$$\n'
    assert rules.math_format_errors(equation) == []
    assert rules.math_format_errors(r'Используйте \(x+y\) внутри строки.')


def test_antenna_report_distinguishes_empty_scans_from_missing_action_selection():
    from runpy import run_path
    from planner.domain import ScheduleCandidate
    from planner.errors import PlannerError
    from planner.plugins.scheduler.checker import check_schedule

    lesson = run_path(str(rules.ROOT / 'tutorials/antenna/18_plugin_example.py'))
    intent = lesson['build_antenna_input'](scan_count=0)
    plan = ScheduleCandidate(name='empty', scenario=intent.scenario, goals=intent.goals)
    assert lesson['mean_scan_duration'](plan)[lesson['METRIC']] == (None, 's')
    del plan.scenario.config['planning_metrics']
    checked = check_schedule(plan)
    with pytest.raises(PlannerError, match=r'^[0-9]{4}_EXAMPLE_SCAN_SELECTION: .*action_kinds'):
        lesson['SummarizePlannedScans'](None).execute(checked, {})
