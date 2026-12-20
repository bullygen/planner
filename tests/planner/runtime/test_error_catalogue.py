"""Public failures have a stable lookup key."""

import json
import re
from importlib.resources import files
from pathlib import Path

from planner.errors import PlannerError


def test_numbered_error_survives_transport_and_reports_provider_failures():
    refused = PlannerError('INPUT_INVALID', 'Укажите длительность', unit='s')
    assert re.fullmatch(r'[0-9]{4}_INPUT_INVALID', refused.code)
    assert refused.to_dict() == {'code': refused.code, 'message': 'Укажите длительность', 'details': {'unit': 's'}}
    assert str(refused).startswith(refused.code)
    assert PlannerError(refused.code, refused.message).code == refused.code
    assert PlannerError('9999_INPUT_INVALID', refused.message).code == refused.code
    assert PlannerError('9876_FUTURE_PROVIDER_ERROR', refused.message).code == '9876_FUTURE_PROVIDER_ERROR'

    from astropy import units as u
    import pytest
    from planner import World

    with pytest.raises(PlannerError) as invalid_channels:
        World.draft("лаборатория").frequency_edges(first=1 * u.GHz, spacing=1 * u.MHz, count=0)
    assert re.fullmatch(r'[0-9]{4}_SPECTRUM_INPUT', invalid_channels.value.code)

    foreign = PlannerError('INSTRUMENT_VENDOR', 'Ошибка внешнего прибора')
    assert foreign.to_dict()['code'] == '0000_EXTERNAL_ERROR'
    assert foreign.details['source_code'] == 'INSTRUMENT_VENDOR'
    assert 'INSTRUMENT_VENDOR' in str(foreign)
    from planner.client import RemoteError, RemotePlanner
    from types import SimpleNamespace

    for symbol in ('INSTRUMENT_VENDOR', '9876_FUTURE_PROVIDER_ERROR'):
        reply = SimpleNamespace(status_code=400, json=lambda: {'code': symbol, 'message': 'Ошибка внешней модели'})
        with pytest.raises(RemoteError) as remote:
            RemotePlanner._response(reply)
        assert remote.value.code == PlannerError(symbol, '').code
        assert remote.value.details['response']['code'] == symbol
    with pytest.raises(RemoteError) as remote:
        RemotePlanner._response(SimpleNamespace(status_code=400, json=foreign.to_dict))
    assert remote.value.details['source_code'] == 'INSTRUMENT_VENDOR'
    assert remote.value.details['response'] == foreign.to_dict()

    from planner.plugins.twin.spacecraft.soap_adapter.adapter import soap_issue
    native = {'severity': 'error', 'code': '01', 'message': '#01 No json file found with name: x',
              'description': 'Не удалось прочитать файл'}
    issue = soap_issue(native)
    assert issue['code'] == '1219_SOAP_ERROR'
    warning = soap_issue({**native, 'severity': 'warning', 'code': '1461_parameters[17]'})
    assert warning['code'] == '1233_SOAP_WARNING'
    assert warning['source_code'] == '1461_parameters[17]'
    assert issue['source_code'] == '01'
    assert issue['message'] == native['message']

    from soap_adapter.issues import parse_soap_issues
    for raw, public in [('SRP_UNAVAILABLE', '1312_SRP_UNAVAILABLE'), ('ORBIT_GRID', '0829_ORBIT_GRID'),
                        ('ORBIT_FORMAT', '0826_ORBIT_FORMAT'), ('THRUSTER_ALLOCATION', '1502_THRUSTER_ALLOCATION')]:
        native_issue, = parse_soap_issues('', f'#{raw} diagnostic', exit_code=1)
        assert native_issue.code == raw
        issue = soap_issue(native_issue.to_dict())
        assert (issue['code'], issue['source_code']) == (public, raw)


def test_current_diagnostic_emitters_use_registered_names(tmp_path):
    import pytest
    from scripts.checks.error_catalogue import baseline_codes, synchronize
    from scripts.checks.error_sources import check_sources

    root = Path(__file__).resolve().parents[3]
    catalogue = json.loads(files('planner').joinpath('error_codes.json').read_text())
    assert catalogue == synchronize(root, baseline=baseline_codes(root), check_sources=check_sources)

    source = tmp_path / 'src/planner/example.py'
    source.parent.mkdir(parents=True)
    source.write_text("""PlannerError('INPUT_INVALID' if valid else 'UNKNOWN_EXAMPLE', 'Ошибка')
reply = {'code': 'INPUT_INVALID'}
error_code('SECOND_EXAMPLE')
check_cycles(graph, 'NEW_CYCLE', 'Есть цикл')
reply = {'code': '511_INPUT_INVALID'}
step_arguments(step, keys, 'WORKFLOW_BROKEN')
raise ValueError('Укажите длительность')
""")
    with pytest.raises(ValueError) as rejected:
        check_sources(tmp_path, catalogue)
    for problem in ['1: UNKNOWN_EXAMPLE', '2: INPUT_INVALID', '3: SECOND_EXAMPLE', '4: NEW_CYCLE',
                    '5: 511_INPUT_INVALID', '6: WORKFLOW_BROKEN', '7: Укажите код']:
        assert 'src/planner/example.py:' + problem in str(rejected.value)
    client = tmp_path / 'src/app/web/src/example.ts'
    client.parent.mkdir(parents=True)
    client.write_text("throw new Error('Проверьте входные параметры')")
    with pytest.raises(ValueError, match='example.ts:1: Укажите код'):
        check_sources(tmp_path, catalogue)
    client.write_text("throw new Error('" + PlannerError('INPUT_INVALID', 'Проверьте параметры').code + ": Проверьте параметры')")
    source.write_text("reply = {'code': error_code('INPUT_INVALID')}\n")
    check_sources(tmp_path, [PlannerError("INPUT_INVALID", "").code])


def test_tutorial_errors_require_a_registered_prefix(tmp_path):
    import pytest
    from scripts.checks.error_sources import check_sources

    lesson = tmp_path / 'tutorials' / 'lesson.py'
    lesson.parent.mkdir()
    catalogue = ['0013_INPUT_INVALID']
    lesson.write_text("""raise ValueError('Укажите длительность')
parser.error('Выберите режим')
raise RuntimeError('9999_NO_SUCH_CODE: ошибка')
raise FileExistsError(path)
""")
    with pytest.raises(ValueError) as rejected:
        check_sources(tmp_path, catalogue)
    for line in range(1, 5):
        assert f'tutorials/lesson.py:{line}:' in str(rejected.value)
    lesson.write_text("""try:
    if invalid:
        raise ValueError('unavailable')
except ValueError:
    return_value = {'code': '0013_INPUT_INVALID'}
parser.error(str(PlannerError('INPUT_INVALID', 'Выберите режим')))
raise RuntimeError(f"{error_code('INPUT_INVALID')}: {failed}")
""")
    check_sources(tmp_path, catalogue)
    files = {'src/planner/plugins/twin/fail.py': "raise ValueError('Нет данных')",
             'src/app/backend/foo.py': "raise RuntimeError('Запуск')",
             'scripts/build.py': "parser.error('Нет пакета')",
             'deploy/start.sh.in': "fail 'Остановка'",
             'deploy/current.sh': "echo 'Не найдено' >&2",
             'deploy/run.py': "raise SystemExit('Нет подключения')",
             'external/spacecraft/soap_adapter/src/check.py': "raise ValueError('Неверное время')"}
    for path, code in files.items():
        dest = tmp_path / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(code)
    with pytest.raises(ValueError) as rejected:
        check_sources(tmp_path, catalogue)
    for path in files:
        assert path + ':1:' in str(rejected.value)


def test_project_input_conflict_has_a_code_and_does_not_add_pending_models():
    import pytest
    from planner.client.project_inputs import add_project_inputs
    from planner.domain import MissionProject, DataProduct

    current = MissionProject(name='current')
    current.add_item(DataProduct(name='shared', format_id='demo', data={'x': 1}))
    supplied = MissionProject(name='supplied')
    supplied.add_item(DataProduct(name='pending', format_id='demo', data={}))
    supplied.add_item(DataProduct(name='shared', format_id='demo', data={'x': 2}))
    with pytest.raises(PlannerError, match='1271_SOURCE_INPUT_CONFLICT') as error:
        add_project_inputs(current, supplied)
    assert error.value.details['object_name'] == 'shared'
    assert current.get_item('pending') is None


def test_error_numbers_append_in_name_order_and_invalid_edits_leave_files_intact(tmp_path):
    import pytest
    from scripts.checks.error_catalogue import synchronize

    registry = tmp_path / 'src/planner/error_codes.json'
    guide = tmp_path / 'docs/planner/architecture/ERRORS.md'
    registry.parent.mkdir(parents=True)
    guide.parent.mkdir(parents=True)
    original = ['0000_EXTERNAL_ERROR', '0013_INPUT_INVALID']
    known = ['| `0000_EXTERNAL_ERROR` | Внешний отказ. Проверьте модель. |',
             '| `0013_INPUT_INVALID` | Ошибка входа. Укажите длительность. |']
    additions = ['| `TIME_INVALID` | Недопустимое время. Задайте начало после эпохи. |',
                 '| `BEAM_EMPTY` | Нет луча. Задайте диаграмму. |']
    def write(keys, rows):
        registry.write_text(json.dumps(keys))
        guide.write_text('# Коды\n\n' + '\n'.join(rows) + '\n')
    def state():
        return registry.read_bytes(), guide.read_bytes()

    for order in (additions, additions[::-1]):
        write(original, known + order)
        pending = state()
        with pytest.raises(ValueError, match='update-errors'):
            synchronize(tmp_path)
        assert state() == pending
        expected = original + ['0014_BEAM_EMPTY', '0015_TIME_INVALID']
        assert synchronize(tmp_path, update=True, baseline=original) == expected
        assert json.loads(registry.read_bytes()) == expected
        assert all(('`' + key + '`') in guide.read_text() for key in expected)
        saved = state()
        assert synchronize(tmp_path, update=True) == synchronize(tmp_path) == expected
        assert state() == saved

    for keys, rows in [
        (original, known + [known[0]]),
        (original, known + ['| `BEAM_EMPTY` |    |']),
        (original, known + ['| `001_BAD_NUMBER` | Неверное значение. Исправьте длину. |']),
        (original, known[:1]),
        (original, known[:1] + [known[1].replace('0013', '0003')]),
        (original, known + [additions[0].replace('TIME_INVALID', '0014_TIME_INVALID')]),
        (original[:1] + ['0012_INPUT_INVALID'], [known[0],known[1].replace('0013','0012')]),
        (original + ['9999_LAST'], known + ['| `9999_LAST` | Занят последний номер. |'] + additions),
    ]:
        write(keys, rows)
        before = state()
        with pytest.raises(ValueError):
            synchronize(tmp_path, update=True, baseline=original)
        assert state() == before


def test_retired_number_is_reserved_but_not_exported(tmp_path):
    import pytest
    from scripts.checks.error_catalogue import synchronize
    from scripts.checks.error_sources import check_sources

    registry = tmp_path / 'src/planner/error_codes.json'
    guide = tmp_path / 'docs/planner/architecture/ERRORS.md'
    registry.parent.mkdir(parents=True)
    guide.parent.mkdir(parents=True)
    original = ['0000_EXTERNAL_ERROR', '0001_UNUSED']
    registry.write_text(json.dumps(original[:1]))
    guide.write_text('| `0000_EXTERNAL_ERROR` | Внешний отказ. |\n| `NEXT` | Следующий. |\n- `0001_UNUSED`\n')
    assert synchronize(tmp_path, update=True, baseline=original) == ['0000_EXTERNAL_ERROR', '0002_NEXT']
    with pytest.raises(ValueError, match='0002_NEXT'):
        check_sources(tmp_path, ['0002_NEXT'])
    registry.write_text(json.dumps(original))
    with pytest.raises(ValueError):
        synchronize(tmp_path, baseline=original)


def test_gap_in_previous_release_cannot_be_filled(tmp_path):
    import pytest
    from scripts.checks.error_catalogue import synchronize

    registry = tmp_path / 'src/planner/error_codes.json'
    guide = tmp_path / 'docs/planner/architecture/ERRORS.md'
    registry.parent.mkdir(parents=True)
    guide.parent.mkdir(parents=True)
    entries = ['0000_EXTERNAL_ERROR', '0001_REASSIGNED', '0002_ACTIVE']
    registry.write_text(json.dumps(entries))
    guide.write_text(''.join(f'| `{code}` | Проверьте ввод. |\n' for code in entries))
    with pytest.raises(ValueError, match='номер'):
        synchronize(tmp_path, baseline=entries[::2])


def test_science_and_standalone_plot_rejections_have_status_codes(tmp_path):
    import pytest
    from planner.plugins.experiment.forms.workflow import analysis_workflow
    from planner.plugins.experiment.runs.plotting import plot_saved

    channel = dict(channel_id='Main', observation='ariadna_nominal', science='workflow_science')
    with pytest.raises(PlannerError, match='^1164_SCIENCE_SEED_INVALID:'):
        analysis_workflow('name', [channel], seed=-1)
    with pytest.raises(ValueError, match=r'^\d{4}_PLOT_FORMAT_UNSUPPORTED:'):
        plot_saved({}, {}, tmp_path, ())
    with pytest.raises(ValueError, match=r'^\d{4}_PLOT_PROTOCOL_MISMATCH:'):
        plot_saved({'protocol_hash':'a'}, {'protocol_hash':'b'}, tmp_path, ('png',))


def test_duplicate_help_fields_report_a_numbered_error():
    import pytest
    from types import SimpleNamespace
    from planner.domain.data.configuration_help import configuration_help
    row = dict(owner='demo', path=['voltage'], domains=[])
    with pytest.raises(PlannerError, match=r'^\d{4}_HELP_PATH_DUPLICATE:'):
        configuration_help([SimpleNamespace(configuration_entries=lambda: [row, row])])
