"""Проверить структуру руководства и обновить навигацию по примерам Python.

Проверка использует исходные файлы и не запускает научные модели.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = {'L1_optimizer', 'L2_scheduler', 'L3_simulator', 'L4_science', 'L5_training',
            'architecture', 'deployment', 'experiment', 'external_modules', 'physics', 'sources', 'temporary'}
ROOT_FILES = {'README.md', 'PROGRESS.md', 'TUTORIALS.md', 'TZ_FULL.md'}
SUBJECTS = {'antenna': 'Наземные антенны', 'spacecraft': 'Космический аппарат',
            'astrometry': 'Астрометрия и каталоги', 'optimization': 'Оптимизация и ограничения',
            'scenarios': 'Сценарии нескольких предметных областей', 'training': 'Обучение',
            'mechanics': 'Механика и внешние цифровые двойники'}
INDEX_START = '<!-- tutorials: generated:start -->'
INDEX_END = '<!-- tutorials: generated:end -->'
TITLES = {
    'network_search_example.py': 'Выбор источника и состава сети без генерации научных данных',
    'short_example.py': 'Короткий ввод и временная история SoapAdapter',
    'svlbi_image_example.py': 'Один скан SOAP и ARIADNA с комплексными видностями',
    'solar_event_example.py': 'Пороговое обнаружение событий и задержка результата',
    'radiometer_example.py': 'Короткая экспозиция SOAP с учебной радиометрией',
    'eop_example.py': 'Один скан с полной ARIADNA и явной моделью ошибок',
    '01_training.py': 'Подготовка данных и обучение модели',
    '02_hierarchy.py': 'Блок наблюдений и перенос сеанса',
    '03_uncertainty.py': 'Отказ станции и неопределённость результата',
    '04_planning_window.py': 'Перепланирование выбранного временного окна',
    '05_spacecraft_catalogue.py': 'Каталог наблюдений космического телескопа',
    '06_spacecraft_scan_and_slew.py': 'Сканирование и перенаведение аппарата',
    '07_spacecraft_target_event.py': 'Добавление внеплановой цели',
    '08_mission_campaigns.py': 'Распределение наблюдений по кампаниям',
    '09_telemetry_inspector.py': 'Просмотр телеметрии антенной сети',
    '10_spacecraft_calibration.py': 'Наблюдение и связанная калибровка',
    '11_spacecraft_spectral_survey.py': 'Последовательность точек спектрального обзора',
    '12_fixed_svlbi_session.py': 'КРСДБ-сеанс внутри программы аппарата',
    '13_svlbi_orbit_window.py': 'Орбита и поиск окон наблюдения',
    '14_svlbi_service_chain.py': 'Сканы, обслуживание и калибровки КРСДБ',
    '15_native_propulsion.py': 'Разгрузка и расход топлива',
    '16_dump_stabilization.py': 'Стабилизация после разгрузки маховиков',
    '17_automatic_momentum_dump.py': 'Выбор ранней разгрузки маховиков',
    '18_svlbi_calibrator_selection.py': 'Выбор калибратора из каталога',
    '19_svlbi_multiday_session.py': 'Разбиение многосуточного сеанса на окна',
    '20_alma_flux_snapshot.py': 'Получение и сохранение данных ALMA',
    '21_orbit_window_workflow.py': 'Создание задачи по орбитальному окну',
    '22_svlbi_receiver_modes.py': 'Подготовка вариантов приёмников и записи',
    '22_antenna_catalogue.py': 'Импорт каталога источников ICRF3',
    'plugin_example.py': 'Расширение приложения: показатель расписания и сохранённый отчёт',
    'external_optimizer.py': 'Внешний оптимизатор SciPy через стандартный L1 API',
    'external_scheduler.py': 'Замена L2 алгоритмом назначения SciPy и ремонт расписания',
    'external_spectrum.py': 'Внешний L4: радиометрические измерения и спектральный индекс через SciPy',
    'external_ppo.py': 'Внешний L5: PPO/Gym, сохранение модели и проверка предложения',
    'mujoco_example.py': 'Новый внешний симулятор MuJoCo и физические пробы GDS',
    '23_antenna_axis_motion.py': 'Смена цели и торможение оси антенны',
    '24_constraint_coverage.py': 'Проверка полноты заданных ограничений',
    '25_routines.py': 'Использование библиотечных процедур',
    '26_antenna_quality.py': 'Участие станций и покрытие неба',
    '27_antenna_visits.py': 'Правила повторных посещений источников',
    '28_antenna_recovery.py': 'Оценка восстановления после отказа',
    '29_antenna_failures.py': 'Настройка отказов антенной сети',
    '30_soft_constraints.py': 'Мягкие предпочтения при планировании',
    '31_hard_constraints.py': 'Обязательные временные ограничения',
    '32_block_search.py': 'Перенос целого блока наблюдений',
    '33_antenna_network.py': 'Резерв доступных станций',
    '34_antenna_plots.py': 'Графики результатов антенных наблюдений',
    '35_antenna_report.py': 'Экспорт сохранённого антенного результата',
    '36_spacecraft_catalogue_document.py': 'Документ каталога космического телескопа',
    '37_observation_contracts.py': 'Условия пригодности научного наблюдения',
    '38_svlbi_geometry.py': 'Геометрическое покрытие и диаграмма РСДБ',
    '39_disable_learned.py': 'Отключение обученной модели в новой задаче',
    '40_system_instrument.py': 'Прибор на аппарате: общая программа и исполнение через SoapAdapter',
    '41_spacecraft_tracking.py': 'Сопровождение аппарата наземной антенной по сохранённой траектории',
    '42_receiver_admission.py': 'Допуск наземного приёмника к бортовому потоку данных',
    '43_system_downlink.py': 'Общий опыт: наблюдение на борту, доставка и научный скан приёмной сети',
    '44_multistation_delivery.py': 'Две станции: общий пункт сборки и независимые получатели',
    '45_system_design.py': 'Выбор параметров общего опыта и повторный расчёт найденного варианта',
    '01_status_and_install.py': 'Состояние установки SoapAdapter',
    '02_validate_payload.py': 'Проверка входных данных SOAP',
    '03_run_propagation.py': 'Расчёт орбиты и ориентации через SoapAdapter',
    '04_run_single_action.py': 'Исполнение одной команды аппарата',
    '05_run_sequence.py': 'Исполнение последовательности команд аппарата',
}


def source_file(module, root=ROOT):
    """Найти собственный Python-модуль без его импорта."""
    roots = {'mission_planner': root / 'src',
             'soap_adapter': root / 'external/spacecraft/soap_adapter/src'}
    base = roots.get(module.split('.')[0])
    if base is None:
        return None
    path = base.joinpath(*module.split('.')).with_suffix('.py')
    if path.is_file():
        return path
    path = path.with_suffix('') / '__init__.py'
    return path if path.is_file() else None


def tutorial_index(root=ROOT):
    """Построить указатель по реальным файлам, импортам и аргументам примеров."""
    docs = root / 'docs'
    lines = ['# Python-примеры и точки входа', '',
        'Таблицы связывают исходный пример с модулями, которые он использует.',
        'Откройте пример, выберите нужную функцию и перенесите небольшой фрагмент',
        'в блокнот с собственными входами. Полный файл может запускать длительный',
        'расчёт; его запуск отличается от чтения или импорта отдельной функции.', '',
        '[Минимальный пример](architecture/API.md) · [Форматы входов](architecture/DATA.md)',
        '· [Внешние библиотеки](external_modules/README.md).', '',
        'Самостоятельные короткие примеры с объяснениями и формулами:',
        '[приёмники, шум и запись](physics/instrumentation/receivers.md),',
        '[паспорт физических параметров](physics/parameters.md),',
        '[форматы входов и результатов](architecture/DATA.md),',
        '[линейное оценивание и статистика](physics/statistics/estimation.md),',
        '[радиометрия одиночного телескопа](L4_science/spacecraft/radiometry.md),',
        '[солнечные измерения и события](L4_science/spacecraft/solar.md),',
        '[определение ПВЗ](L4_science/astrometry/eop.md),',
        '[полная модель задержек ARIADNA](external_modules/ARIADNA.md),',
        '[видности и изображение КРСДБ](L4_science/spacecraft/interferometry.md),',
        '[публичный API GDS](external_modules/GDS.md),',
        '[расписание и перепланирование](L2_scheduler/optimization/gds.md),',
        '[замена алгоритма L2 внешним пакетом SciPy](L2_scheduler/external.md),',
        '[публичный API SOAP](external_modules/SOAP.md),',
        '[объекты, журнал и повтор операций MSB](external_modules/MSB.md),',
        '[подключение модулей и границы пяти уровней](architecture/EXTENSIONS.md),',
        '[физическое исполнение аппарата](L3_simulator/spacecraft/simulator.md),',
        '[новый цифровой двойник через MuJoCo API](L3_simulator/external.md),',
        '[накопители и поступление данных](L3_simulator/spacecraft/storage.md),',
        '[исполнение наземной сети](L3_simulator/antenna/simulator.md),',
        '[антенные окна и события](L2_scheduler/antenna/network.md),',
        '[выбор источников и состава сети](L1_optimizer/antenna/network.md),',
        '[общий многокритериальный поиск](L1_optimizer/optimization/search.md),',
        '[внешний алгоритм L1 на примере SciPy](L1_optimizer/external.md),',
        '[параметры и порядок пачек КРСДБ](L1_optimizer/spacecraft/interferometry.md),',
        '[наблюдения, калибровки и окна аппарата](L2_scheduler/spacecraft/observations.md),',
        '[доставка и возраст данных](L4_science/data_transport/delivery.md).', '']
    default_intro = '\n'.join(lines)
    lines = []
    seen = set()
    for group, label in SUBJECTS.items():
        files = sorted((root / 'tutorials' / group).rglob('*.py'))
        if not files:
            continue
        lines += ['## ' + label, '', '| Пример | Python API | Аргументы командной строки |', '| --- | --- | --- |']
        for path in files:
            seen.add(path)
            tree = ast.parse(path.read_text())
            if path.name not in TITLES:
                raise ValueError('Добавьте понятное название примера: ' + str(path.relative_to(root)))
            title = TITLES[path.name]
            title = title.replace('|', '/')
            references, arguments = [], []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    module_path = source_file(node.module, root)
                    if module_path is not None:
                        for name in node.names:
                            if name.name != '*' and not name.name.startswith('_'):
                                references.append((node.module, name.name, module_path))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'add_argument':
                    arguments += [arg.value for arg in node.args if isinstance(arg, ast.Constant) and
                                  isinstance(arg.value, str) and arg.value.startswith('--')]
            references.sort(key=lambda row: (row[0] == 'mission_planner.plugins.parameters',
                not ('.scenarios.' in row[0] or '.physics.' in row[0] or '.plugins.' in row[0]), row[0], row[1]))
            refs = []
            for module, name, target in references:
                value = f'[{name}]({os.path.relpath(target, docs)})'
                if value not in refs:
                    refs.append(value)
                if len(refs) == 2:
                    break
            options = ', '.join('`' + value + '`' for value in list(dict.fromkeys(arguments))[:4]) or 'См. функции в файле'
            if len(set(arguments)) > 4:
                options += ', другие — в файле'
            lines.append(f'| [{title}]({os.path.relpath(path, docs)}) | '+('; '.join(refs) or 'Самостоятельный пример')+' | '+options+' |')
        lines.append('')
    unclassified = {p for p in (root / 'tutorials').rglob('*.py') if p.name != '__init__.py'} - seen
    if unclassified:
        raise ValueError('Примеры без предметной группы: ' + ', '.join(str(p.relative_to(root)) for p in sorted(unclassified)))
    lines += ['Указатель обновляется командой `python scripts/check_documentation.py --update-tutorials`.',
              'Ссылки Python API ведут к исходным определениям. Физический смысл, формулы,',
              'входы, результаты и примеры описываются в главах Markdown-руководства.', '']
    generated = '\n'.join(lines)
    path = docs / 'TUTORIALS.md'
    if path.is_file():
        current = path.read_text()
        if current.count(INDEX_START) != 1 or current.count(INDEX_END) != 1:
            raise ValueError('TUTORIALS.md требует одну пару границ автоматически обновляемых таблиц')
        intro, _, tail = current.partition(INDEX_START)
        _, separator, after = tail.partition(INDEX_END)
        if not separator:
            raise ValueError('Нарушен порядок границ таблиц TUTORIALS.md')
        return intro + INDEX_START + '\n\n' + generated + '\n' + INDEX_END + after
    return default_intro + '\n' + INDEX_START + '\n\n' + generated + '\n' + INDEX_END + '\n'


def check(root=ROOT):
    """Отклонить смешение руководства с отчётами, старые каталоги и битые ссылки."""
    docs = root / 'docs'
    errors = []
    for item in docs.iterdir():
        if (item.is_dir() and item.name not in SECTIONS or
                item.is_file() and item.name not in ROOT_FILES):
            errors.append(f'Не предусмотрено в корне docs: {item.name}')
    for forbidden in ('previous_docs', 'archive', 'archives'):
        if any(path.is_dir() and path.name == forbidden for path in (docs / 'temporary').rglob('*')):
            errors.append('Полная копия прежней документации не допускается: ' + forbidden)
    for name in ROOT_FILES:
        if not (docs / name).is_file():
            errors.append('Отсутствует docs/' + name)
    if (docs / 'TUTORIALS.md').is_file() and (docs / 'TUTORIALS.md').read_text() != tutorial_index(root):
        errors.append('TUTORIALS.md не соответствует текущим Python-примерам')
    for path in (docs / 'sources/project').rglob('*'):
        if path.is_file() and not re.fullmatch(r'\d{8}_[^/]+\.md', path.name):
            errors.append('Имя исходного документа: ' + str(path.relative_to(root)))
    pattern = re.compile(r'(?<!!)\[[^\]]+\]\(([^\s)]+)(?:\s+"[^"]*")?\)')
    for path in docs.rglob('*.md'):
        if path.is_relative_to(docs / 'sources/project'):
            continue  # Предоставленные исходники сохраняются без редакторских изменений.
        text = path.read_text()
        relative = path.relative_to(docs)
        errors.extend(f'{relative}: {error}' for error in math_format_errors(text))
        normative = len(relative.parts) > 1 and relative.parts[0] not in {'goal', 'temporary', 'sources'}
        if re.search(r'\b[0-9a-fA-F]{16,64}\b', text):
            errors.append(f'Длинный служебный идентификатор: {relative}')
        if normative:
            forbidden = (r'\b(?:W\d{2}|P[1-8])\b|\b20\d{2}[-_]\d{2}[-_]\d{2}\b|'
                         r'\b\d+\s+(?:passed|failed|тестов|тестов\s+пройдено)\b|'
                         r'не заверш[её]н|планируется|осталось сделать|будет реализован')
            if re.search(forbidden, text, re.I):
                errors.append(f'План или отчёт внутри руководства: {relative}')
        prose = re.sub(r'```.*?```', '', text, flags=re.S)
        for match in pattern.finditer(prose):
            uri = urlsplit(match[1])
            if uri.scheme or uri.netloc or not uri.path or uri.path.startswith('/'):
                continue
            target = (path.parent / unquote(uri.path)).resolve()
            optional = target.is_relative_to(docs / 'sources/articles') or target.is_relative_to(docs / 'sources/project')
            if not target.exists() and not optional:
                errors.append(f'{relative}: отсутствует {match[1]}')
    if errors:
        raise ValueError('\n'.join(errors))
    return {'documents': len(list(docs.rglob('*.md'))), 'tutorials': len(list((root / 'tutorials').rglob('*.py')))}


def math_format_errors(text):
    """Формулы руководства — только отдельные блоки $$ с пустыми строками."""
    prose = re.sub(r'```.*?```|~~~.*?~~~|`+[^`\n]+`+', '', text, flags=re.S)
    errors = []
    if re.search(r'\\[()\[\]]', prose):
        errors.append('Используйте отдельный блок $$ вместо разделителей LaTeX в тексте')
    opened = False
    lines = prose.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == '$$':
            if line != '$$':
                errors.append('Разделитель $$ должен начинаться в начале строки')
            neighbor = index + 1 if opened else index - 1
            if 0 <= neighbor < len(lines) and lines[neighbor].strip():
                errors.append('Формула должна отделяться от текста пустой строкой')
            opened = not opened
        elif '$' in line:
            errors.append('Не размещайте формулы внутри строки или таблицы; используйте отдельный блок $$')
    if opened:
        errors.append('Не закрыт блок формулы $$')
    for block in re.findall(r'\$\$(.*?)\$\$', prose, flags=re.S):
        for literal in re.finditer(r'\\(?:text|texttt|textrm|textbf|textit)\{([^{}]*)\}', block):
            if re.search(r'(?<!\\)(?:\\\\)*_', literal[1]):
                errors.append(r'В текстовой команде формулы экранируйте подчёркивание как \_ (требование KaTeX)')
    return list(dict.fromkeys(errors))


def check_katex(module, root=ROOT):
    """Проверить формулы настоящим KaTeX без сохранения HTML-страниц.

    module — путь к установленному для разработки пакету KaTeX или его JS-файлу.
    Node/KaTeX не нужны для обычной проверки структуры и Python-примеров.
    """
    blocks = []
    docs = root / 'docs'
    for path in sorted(docs.rglob('*.md')):
        if path.is_relative_to(docs / 'sources'):
            continue
        prose = re.sub(r'```.*?```|~~~.*?~~~|`+[^`\n]+`+',
                       lambda match: '\n' * match[0].count('\n'), path.read_text(), flags=re.S)
        for match in re.finditer(r'^\$\$\s*\n(.*?)\n\$\$$', prose, flags=re.M | re.S):
            blocks.append({'file': str(path.relative_to(root)),
                           'line': prose[:match.start()].count('\n') + 1, 'formula': match[1]})
    javascript = r'''
const katex = require(process.argv[1]);
const blocks = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const errors = [];
for (const entry of blocks) {
    try {
        katex.renderToString(entry.formula, {
            displayMode: true, throwOnError: true, strict: 'ignore', trust: false,
        });
    } catch (error) {
        errors.push(`${entry.file}:${entry.line}: ${error.message}`);
    }
}
process.stdout.write(JSON.stringify({katex_version: katex.version, formulas: blocks.length, errors}));
'''
    result = subprocess.run(['node', '-e', javascript, str(Path(module).resolve(strict=True))],
                            input=json.dumps(blocks), text=True, capture_output=True, check=True)
    report = json.loads(result.stdout)
    if report['errors']:
        raise ValueError('\n'.join(report['errors']))
    return {key: report[key] for key in ('katex_version', 'formulas')}


def check_examples(paths, root=ROOT):
    """Исполнить только явно помеченные самостоятельные примеры руководства."""
    pattern = re.compile(r'<!-- example: runnable ([a-z0-9_]+) -->\s*```python\n(.*?)\n```', re.S)
    checked = []
    for relative in paths:
        path = (root / 'docs' / relative).resolve()
        if (not path.is_relative_to(root / 'docs') or
                path.relative_to(root / 'docs').parts[0] in {'sources', 'goal', 'temporary'}):
            raise ValueError('Примеры проверяются только в основном руководстве')
        blocks = pattern.findall(path.read_text())
        if not blocks:
            raise ValueError('Нет помеченных самостоятельных примеров: ' + relative)
        for name, code in blocks:
            namespace = {'__name__': '__documentation_example__'}
            exec(compile(code, str(path) + ':' + name, 'exec'), namespace)
            checked.append(str(path.relative_to(root)) + ':' + name)
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update-tutorials', action='store_true')
    parser.add_argument('--katex-module', type=Path, help='Путь к локальному пакету KaTeX для проверки формул через Node')
    parser.add_argument('--examples', nargs='+', metavar='DOC', help='Проверить помеченные Python-примеры; пути относительно docs')
    args = parser.parse_args()
    if args.update_tutorials:
        (ROOT / 'docs/TUTORIALS.md').write_text(tutorial_index())
    print(check())
    if args.katex_module is not None:
        print('Проверка KaTeX:', check_katex(args.katex_module))
    if args.examples:
        checked = check_examples(args.examples)
        print('Проверены самостоятельные примеры:', len(checked))
        for example in checked:
            print(example)


if __name__ == '__main__':
    main()
