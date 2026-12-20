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
    with pytest.raises(PlannerError, match=r'^[0-9]{4}_EXAMPLE_ARGUMENTS_INVALID: .*action_kinds'):
        lesson['SummarizePlannedScans'](None).run_schedulecandidate(checked, {})


def test_lesson_programs_keep_physical_inputs_local_and_independent():
    from runpy import run_path
    from planner.errors import PlannerError
    from planner.presets.antenna import build_antenna_input
    from planner.presets.spacecraft import build_spacecraft_input, pointing_program

    antenna = run_path('tutorials/antenna/08_antenna_visits.py')['build_antenna_input']
    spacecraft = run_path('tutorials/spacecraft/02_spacecraft_scan_and_slew.py')['build_spacecraft_input']
    network = antenna(seed=21, scan_count=11)
    assert network.to_dict() == build_antenna_input(seed=21, scan_count=11).to_dict()
    stations = network.scenario.config['stations']
    stations[0]['initial_state']['az_deg'] = 2.
    assert stations[1]['initial_state']['az_deg'] == 180.
    short = spacecraft(exposure_s=3.)
    assert short.to_dict() == build_spacecraft_input(exposure_s=3.).to_dict()
    config = short.scenario.config
    initial = config['soap_payload']['spacecraft']['quaternion'].copy()
    rolled = pointing_program(seed=42, exposure_s=3., scan_count=2, config=config, max_angle_deg=79.95,
                              roll_axis_body=[0., 0., 1.], roll_rad=0.25, pointing_tolerance_rad=0.0001,
                              time_quantum_s=1.)
    assert rolled.scenario.config['soap_payload']['spacecraft']['quaternion'] != initial
    assert config['soap_payload']['spacecraft']['quaternion'] == initial
    with pytest.raises(PlannerError, match='DEMO_CONFIG_INVALID'):
        spacecraft(exposure_s=1.99)


def test_published_tutorials_cover_nine_projects_and_ten_workflows():
    root = rules.ROOT / 'tutorials'
    projects = sorted(p.name for p in (root / 'scenarios').iterdir() if p.name != '__pycache__')
    assert projects == [f'S{i:02}' for i in range(1, 10)]
    assert len(list((root / 'workflows').glob('*.py'))) == 10
    assert rules.tutorial_issues() == []
    index = rules.tutorial_index()
    for code in projects:
        assert index.count(f'[{code}. ') == 1
        assert f'../../tutorials/scenarios/{code}/main.py)' in index
        assert f'../../tutorials/scenarios/{code}/world.py)' in index
        assert f"../../tutorials/scenarios/{code}/variants.py)" in index


def test_project_is_one_lesson_but_all_its_files_are_checked(tmp_path):
    for i in range(1, 10):
        example(tmp_path, f'scenarios/S{i:02}/world.py')
        example(tmp_path, f'scenarios/S{i:02}/main.py',
                "def make_project(): return load_world_project(__file__, 'world.py')")
    extra = example(tmp_path, 'scenarios/S08/reference_world.py')
    assert rules.tutorial_issues(tmp_path) == []
    extra.write_text('import aps_app\n')
    assert any('reference_world.py' in message for message in rules.tutorial_issues(tmp_path))
    extra.write_text('from pathlib import Path\nPath("../S07/main.py").read_text()')
    assert any('reference_world.py' in message for message in rules.tutorial_issues(tmp_path))
    extra.write_text('pass')
    extra.with_name('world.py').unlink()
    assert any('world.py' in message for message in rules.tutorial_issues(tmp_path))


def test_published_project_references_must_stay_inside_download(tmp_path):
    from scripts.checks.tutorials import project_files

    directory = tmp_path / 'S08'
    directory.mkdir()
    (directory / 'world.py').write_text('pass')
    info = directory / 'main.py'
    info.write_text("def make_project(): return load_world_project(__file__, 'world.py', 'reference_world.py')\n"
                    "compare = run_path(str(Path(__file__).with_name('compare.py')))['compare']")
    with pytest.raises(ValueError, match='compare.py') as error:
        project_files(directory)
    assert 'reference_world.py' in str(error.value)
    for name in ('compare.py', 'reference_world.py'):
        (directory / name).write_text('pass')
    assert len(project_files(directory)) == 4
    info.write_text("run_path(str(Path(__file__).with_name('../S07/main.py')))")
    with pytest.raises(ValueError, match='S07/main.py'):
        project_files(directory)
    info.write_text("def make_project(): return load_world_project(__file__, 'world.py')")
    (directory / 'world_inputs.json').write_text('{}')
    with pytest.raises(ValueError, match='world_inputs.json'):
        project_files(directory)


def test_scenario_may_load_only_a_module_shipped_in_its_directory(tmp_path):
    source = ('from pathlib import Path\nfrom runpy import run_path\n'
              'data = run_path(str(Path(__file__).with_name("variants.py")))\n')
    lesson = example(tmp_path, 'scenarios/S05/main.py', source)
    example(tmp_path, 'scenarios/S05/variants.py')
    assert all('main.py:' not in message for message in rules.tutorial_issues(tmp_path))
    lesson.write_text(source.replace('variants.py', 'missing.py'))
    assert any('main.py:' in message for message in rules.tutorial_issues(tmp_path))
    lesson.write_text(source.replace('Path(__file__).with_name("variants.py")', 'Path.cwd() / "unknown.py"'))
    assert any('main.py:' in message for message in rules.tutorial_issues(tmp_path))
