"""Проверить структуру руководства и обновить навигацию по примерам Python.

Проверка использует исходные файлы и не запускает научные модели.
"""
import argparse
import ast
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from scripts.checks.tutorials import EXAMPLES, entries, project_issues

ROOT = Path(__file__).resolve().parents[2]
SECTIONS = {'planner', 'app', 'agents'}
ROOT_FILES = {'README.md'}
OPTIONAL_ROOT_FILES = {'PROGRESS.md'}  # Requested entrypoint; detailed status stays in docs/app.
BOOK_SECTIONS = {
    'planner': {'L1_optimizer', 'L2_scheduler', 'L3_simulator', 'L4_science', 'L5_training',
                'architecture', 'deployment', 'experiment', 'external_modules', 'physics', 'sources'},
    'app': {'architecture', 'deployment', 'guide', 'sources'},
}
BOOK_FILES = {'planner': {'README.md', 'TUTORIALS.md'}, 'app': {'README.md', 'PROGRESS.md'}}
SUBJECTS = {'antenna': 'Наземные антенны', 'spacecraft': 'Космический аппарат',
            'astrometry': 'Астрометрия и каталоги', 'optimization': 'Оптимизация и ограничения',
            'scenarios': 'Проекты наблюдений S01–S09',
            'workflows': 'Сценарии нескольких предметных областей', 'training': 'Обучение',
            'mechanics': 'Механика и внешние цифровые двойники'}
INDEX_START = '<!-- tutorials: generated:start -->'
INDEX_END = '<!-- tutorials: generated:end -->'
TITLES = {
    'antenna/01_hierarchy.py': 'Блок наблюдений и перенос сеанса',
    'antenna/02_uncertainty.py': 'Отказ станции и неопределённость результата',
    'antenna/03_planning_window.py': 'Перепланирование выбранного временного окна',
    'antenna/04_telemetry_inspector.py': 'Просмотр телеметрии антенной сети',
    'antenna/05_antenna_catalogue.py': 'Импорт каталога источников ICRF3',
    'antenna/06_antenna_axis_motion.py': 'Смена цели и торможение оси антенны',
    'antenna/07_antenna_quality.py': 'Участие станций и покрытие неба',
    'antenna/08_antenna_visits.py': 'Правила повторных посещений источников',
    'antenna/09_antenna_recovery.py': 'Оценка восстановления после отказа',
    'antenna/10_antenna_failures.py': 'Настройка отказов антенной сети',
    'antenna/11_antenna_network.py': 'Резерв доступных станций',
    'antenna/12_antenna_plots.py': 'Графики результатов антенных наблюдений',
    'antenna/13_antenna_report.py': 'Собственная схема отчёта и сохранение DataProduct',
    'antenna/14_spacecraft_tracking.py': 'Сопровождение аппарата наземной антенной по сохранённой траектории',
    'antenna/15_external_ppo.py': 'Внешний L5: PPO/Gym, сохранение модели и проверка предложения',
    'antenna/16_external_spectrum.py': 'Внешний L4: радиометрические измерения и спектральный индекс через SciPy',
    'antenna/17_network_search_example.py': 'Выбор источника и состава сети без генерации научных данных',
    'antenna/18_plugin_example.py': 'Расширение приложения: показатель расписания и сохранённый отчёт',
    'antenna/19_instruments.py': 'Одна динамическая антенна и отдельные модели нескольких приборов',
    'astrometry/01_alma_flux_snapshot.py': 'Получение и сохранение данных ALMA',
    'astrometry/02_eop_example.py': 'Один скан с полной ARIADNA и явной моделью ошибок',
    'mechanics/01_mujoco_example.py': 'Новый внешний симулятор MuJoCo и физические пробы GDS',
    'optimization/01_constraint_coverage.py': 'Проверка полноты заданных ограничений',
    'optimization/02_routines.py': 'Использование библиотечных процедур',
    'optimization/03_soft_constraints.py': 'Мягкие предпочтения при планировании',
    'optimization/04_hard_constraints.py': 'Обязательные временные ограничения',
    'optimization/05_block_search.py': 'Перенос целого блока наблюдений',
    'optimization/06_system_design.py': 'Выбор параметров общего опыта и повторный расчёт найденного варианта',
    'optimization/07_external_optimizer.py': 'Внешний оптимизатор SciPy через стандартный L1 API',
    'optimization/08_external_scheduler.py': 'Замена L2 алгоритмом назначения SciPy и ремонт расписания',
    'optimization/09_antenna_study.py': 'Серия опытов на трёх антеннах и поиск L1 с метрикой из скрипта',
    'workflows/01_user_blocks.py': 'Свой блок и явные области анализа одного исполнения',
    'workflows/02_svlbi_orbit_window.py': 'Орбита и поиск окон наблюдения',
    'workflows/03_svlbi_service_chain.py': 'Сканы, обслуживание и калибровки КРСДБ',
    'workflows/04_svlbi_calibrator_selection.py': 'Выбор калибратора из каталога',
    'workflows/05_windowed_execution.py': 'Собственная программа окон и перенос физического состояния',
    'workflows/06_orbit_window_workflow.py': 'Создание задачи по орбитальному окну',
    'workflows/07_svlbi_receiver_modes.py': 'Подготовка вариантов приёмников и записи',
    'workflows/08_svlbi_geometry.py': 'Геометрическое покрытие и диаграмма РСДБ',
    'scenarios/S05/main.py': 'Общий опыт: наблюдение на борту, доставка и научный скан приёмной сети',
    'workflows/09_multistation_delivery.py': 'Две станции: общий пункт сборки и независимые получатели',
    'scenarios/S01/main.py': 'Серия РСДБ космос–Земля с GDS, SOAP, ARIADNA и изображением',
    'workflows/10_science_workflow.py': 'Конструктор и повторные pipeline через номинальный L4',
    'scenarios/S02/main.py': 'Спектральная линия, общий опорный скан и две разгрузки аппарата',
    'scenarios/S03/main.py': 'Три станции, четыре источника ICRF3 и оценка параметров вращения Земли',
    'scenarios/S09/main.py': 'Совместные межбортовые видности и поток источника',
    'scenarios/S04/main.py': 'Два солнечных радиометра и доставка событий',
    'scenarios/S08/main.py': 'Две формы экрана, момент солнечного давления и нагрузка маховиков',
    'scenarios/S06/main.py': 'Графовый Transformer и GDS на отдельных семействах сеансов РСДБ',
    'scenarios/S07/main.py': 'Перенос внешнего Decision Transformer между программами наблюдений',
    'spacecraft/01_spacecraft_catalogue.py': 'Каталог наблюдений космического телескопа',
    'spacecraft/02_spacecraft_scan_and_slew.py': 'Сканирование и перенаведение аппарата',
    'spacecraft/03_spacecraft_target_event.py': 'Добавление внеплановой цели',
    'spacecraft/04_mission_campaigns.py': 'Распределение наблюдений по кампаниям',
    'spacecraft/05_spacecraft_calibration.py': 'Наблюдение и связанная калибровка',
    'spacecraft/06_spacecraft_spectral_survey.py': 'Последовательность точек спектрального обзора',
    'spacecraft/07_native_propulsion.py': 'Разгрузка и расход топлива',
    'spacecraft/08_dump_stabilization.py': 'Стабилизация после разгрузки маховиков',
    'spacecraft/09_automatic_momentum_dump.py': 'Выбор ранней разгрузки маховиков',
    'spacecraft/10_spacecraft_catalogue_document.py': 'Документ каталога космического телескопа',
    'spacecraft/11_observation_contracts.py': 'Условия пригодности научного наблюдения',
    'spacecraft/12_system_instrument.py': 'Прибор на аппарате: общая программа и исполнение через SoapAdapter',
    'spacecraft/13_receiver_admission.py': 'Допуск наземного приёмника к бортовому потоку данных',
    'spacecraft/14_space_space_delays.py': 'Общий опыт двух КА и полные задержки космос–космос',
    'spacecraft/15_radiometer_example.py': 'Короткая экспозиция SOAP с учебной радиометрией',
    'spacecraft/16_solar_event_example.py': 'Пороговое обнаружение событий и задержка результата',
    'spacecraft/soap/01_status_and_install.py': 'Состояние установки SoapAdapter',
    'spacecraft/soap/02_validate_payload.py': 'Проверка входных данных SOAP',
    'spacecraft/soap/03_run_propagation.py': 'Расчёт орбиты и ориентации через SoapAdapter',
    'spacecraft/soap/04_run_single_action.py': 'Исполнение одной команды аппарата',
    'spacecraft/soap/05_run_sequence.py': 'Исполнение последовательности команд аппарата',
    'spacecraft/soap/06_short_example.py': 'Короткий ввод и временная история SoapAdapter',
    'training/01_training.py': 'Подготовка данных и обучение модели',
    'training/02_disable_learned.py': 'Отключение обученной модели в новой задаче',
}


def tutorial_issues(root=ROOT):
    """Нумерация локальна папке; учебный файл не загружает соседние примеры."""
    files = sorted(path for path in (root / 'tutorials').rglob('*.py') if path.name != '__init__.py')
    names = {path.name for path in files}
    folders, errors = {}, project_issues(root)
    for path in files:
        relative = path.relative_to(root / 'tutorials')
        project = relative.parts[1] if relative.parts[0] == 'scenarios' and len(relative.parts) > 2 else None
        if not project:
            match = re.fullmatch(r'(\d{2})_.+\.py', path.name)
            folders.setdefault(path.parent, []).append(int(match.group(1)) if match else 0)
            if not match:
                errors.append(f'У примера нужен номер внутри папки: {relative}')
        try:
            tree = ast.parse(path.read_text(), filename=str(path))
        except SyntaxError as error:
            errors.append(f'Синтаксис примера {relative}: {error.msg}')
            continue
        for script in re.findall(r'\btutorials/[\w./-]+\.py\b', ast.get_docstring(tree) or ''):
            if script != path.relative_to(root).as_posix():
                errors.append(f'Исправьте путь запуска в {relative}. Указан {script}')
        forbidden = {'tutorials', 'runpy', 'aps_app', 'scripts'} | EXAMPLES
        local_modules = {f'str(Path(__file__).with_name({module.name!r}))'
                         for module in path.parent.glob('*.py') if module != path} if project else set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if (project and node.module == 'runpy' and not node.level and
                        all(alias.name == 'run_path' and not alias.asname for alias in node.names)):
                    continue
                if node.level or (node.module or '').split('.')[0] in forbidden:
                    errors.append(f'Пример должен быть самостоятельным, без импорта другого примера или приложения: {relative}:{node.lineno}')
            elif isinstance(node, ast.Import):
                if any(alias.name.split('.')[0] in forbidden for alias in node.names):
                    errors.append(f'Пример должен быть самостоятельным, без загрузки другого примера или приложения: {relative}:{node.lineno}')
            elif isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'run_path':
                if not node.args or ast.unparse(node.args[0]) not in local_modules:
                    errors.append(f'Загружайте только файлы из папки проекта: {relative}:{node.lineno}')
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                mentioned = set(re.findall(r'(?<![\w.-])\d{2}_[\w-]+\.py(?![\w.-])', node.value))
                peers = (mentioned & names) - {path.name}
                peers.update(set(re.findall(r'\b(S0[1-9])/', node.value)) - {project})
                if peers:
                    errors.append(f'Задайте необходимые входы в самом примере {relative}; ссылки на другие файлы: {", ".join(sorted(peers))}')
    for folder, numbers in folders.items():
        if sorted(numbers) != list(range(1, len(numbers) + 1)):
            errors.append(f'Номера в {folder.relative_to(root / "tutorials")} должны идти от 01 без пропусков и повторений')
    return errors


def tutorial_index(root=ROOT):
    """Построить указатель по файлам и аргументам командной строки."""
    docs = root / 'docs/planner'
    lines = ['# Python-примеры и точки входа', '',
        'Таблицы связывают исходный пример с модулями, которые он использует.',
        'Откройте пример, выберите нужную функцию и перенесите небольшой фрагмент',
        'в блокнот с собственными входами. Полный файл может запускать длительный',
        'расчёт; его запуск отличается от чтения или импорта отдельной функции.', '',
        '[Минимальный пример](architecture/API.md), [Форматы входов](architecture/DATA.md),',
        '[Внешние библиотеки](external_modules/README.md).', '',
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
    lines = ['В S01–S09 положите main.py и world.py рядом. Скрипт variants.py нужен для серии расчётов.',
             'В остальных разделах каждый пронумерованный файл можно запускать отдельно.', '']
    lessons = entries(root)
    seen = set()
    for group, label in SUBJECTS.items():
        base = root / 'tutorials' / group
        files = sorted((path for path in lessons if path.is_relative_to(base)),
                       key=lambda path: (path.parent != base, str(path.parent), path.name))
        if not files:
            continue
        lines += ['## ' + label, '']
        previous_folder = None
        for path in files:
            folder = base if group == 'scenarios' else path.parent
            if folder != previous_folder:
                if previous_folder is not None:
                    lines.append('')
                if folder != base:
                    relative_folder = path.parent.relative_to(root / 'tutorials').as_posix()
                    lines += ['### ' + ('SoapAdapter' if relative_folder == 'spacecraft/soap' else relative_folder),
                              '', '`' + relative_folder + '`', '']
                heading = 'Один расчёт из папки проекта' if group == 'scenarios' else 'Аргументы командной строки'
                lines += [f'| Пример | {heading} |', '| --- | --- |']
                previous_folder = folder
            seen.add(path)
            tree = ast.parse(path.read_text())
            tutorial_key = path.relative_to(root / 'tutorials').as_posix()
            if tutorial_key not in TITLES:
                raise ValueError('2538_DOC_EXAMPLE_TITLE: Добавьте понятное название примера: ' + str(path.relative_to(root)))
            title = TITLES[tutorial_key]
            number = path.parent.name if group == 'scenarios' else path.name.split('_', 1)[0]
            title = number + '. ' + title.replace('|', '/')
            arguments = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'add_argument':
                    arguments += [arg.value for arg in node.args if isinstance(arg, ast.Constant) and
                                  isinstance(arg.value, str) and arg.value.startswith('--')]
            options = ', '.join('`' + value + '`' for value in list(dict.fromkeys(arguments))[:4]) or 'См. функции в файле'
            if len(set(arguments)) > 4:
                options += ', другие — в файле'
            links = [f'[{title}]({os.path.relpath(path, docs)})']
            if group == 'scenarios':
                options = '`python -I main.py`'
                for module in ('world.py', 'variants.py'):
                    world = path.with_name(module)
                    if world.is_file():
                        links.append(f'[{module}]({os.path.relpath(world, docs)})')
            lines.append('| ' + ' · '.join(links) + ' | ' + options + ' |')
        lines.append('')
    unclassified = lessons - seen
    if unclassified:
        raise ValueError('2533_DOC_EXAMPLE_GROUP: Примеры без предметной группы: ' + ', '.join(str(p.relative_to(root)) for p in sorted(unclassified)))
    lines += ['Указатель обновляется командой `python scripts/planner/check_documentation.py --update-tutorials`.', '']
    generated = '\n'.join(lines)
    path = docs / 'TUTORIALS.md'
    if path.is_file():
        current = path.read_text()
        if current.count(INDEX_START) != 1 or current.count(INDEX_END) != 1:
            raise ValueError('2542_DOC_TABLE_MARKERS: TUTORIALS.md требует одну пару границ автоматически обновляемых таблиц')
        intro, _, tail = current.partition(INDEX_START)
        _, separator, after = tail.partition(INDEX_END)
        if not separator:
            raise ValueError('2543_DOC_TABLE_ORDER: Нарушен порядок границ таблиц TUTORIALS.md')
        return intro + INDEX_START + '\n\n' + generated + '\n' + INDEX_END + after
    return default_intro + '\n' + INDEX_START + '\n\n' + generated + '\n' + INDEX_END + '\n'


def check(root=ROOT, *, book=None):
    """Отклонить смешение руководства с отчётами, старые каталоги и битые ссылки."""
    docs = root / 'docs'
    errors = tutorial_issues(root) if book in (None, 'planner') else []
    for item in docs.iterdir():
        if (item.is_dir() and item.name not in SECTIONS | {'personal'} or
                item.is_file() and item.name not in ROOT_FILES | OPTIONAL_ROOT_FILES):
            errors.append(f'Не предусмотрено в корне docs: {item.name}')
    for forbidden in ('previous_docs', 'archive', 'archives'):
        if any(path.is_dir() and path.name == forbidden for path in (docs / 'agents').rglob('*')):
            errors.append('Полная копия прежней документации не допускается: ' + forbidden)
    for name in ROOT_FILES:
        if not (docs / name).is_file():
            errors.append('Отсутствует docs/' + name)
    for selected_book, sections in BOOK_SECTIONS.items():
        if book is not None and selected_book != book:
            continue
        directory = docs / selected_book
        for name in BOOK_FILES[selected_book]:
            if not (directory / name).is_file():
                errors.append(f'Отсутствует docs/{selected_book}/{name}')
        if directory.is_dir():
            for item in directory.iterdir():
                if (item.is_dir() and item.name not in sections or item.is_file() and item.name not in BOOK_FILES[selected_book]):
                    errors.append(f'Не предусмотрено в руководстве {selected_book}: {item.name}')
    if book in (None, 'planner') and (docs / 'planner/TUTORIALS.md').is_file() and (docs / 'planner/TUTORIALS.md').read_text() != tutorial_index(root):
        errors.append('TUTORIALS.md не соответствует текущим Python-примерам')
    source_roots = [docs / name / 'sources' for name in BOOK_SECTIONS if book is None or name == book]
    # Local originals stay outside the book. Only references from published chapters have a naming contract.
    def project_source(path):
        return any(path.is_relative_to(source / 'project') for source in source_roots)

    pattern = re.compile(r'(?<!!)\[[^\]]+\]\(([^\s)]+)(?:\s+"[^"]*")?\)')
    chapters = {path for path in (docs if book is None else docs / book).rglob('*.md') if not path.is_relative_to(docs / 'personal') and not project_source(path)}
    entry_guides = {
        'planner': ('README.md', 'tutorials/README.md', 'external/README.md', 'external/spacecraft/soap_adapter/README.md'),
        'app': ('docs/README.md', 'src/app/ide_extension/README.md', 'tests/README.md'),
    }
    for owner, names in entry_guides.items():
        if book is None or book == owner:
            chapters.update(root / name for name in names if (root / name).is_file())
    for path in sorted(chapters):
        text = path.read_text()
        relative = path.relative_to(docs) if path.is_relative_to(docs) else path.relative_to(root)
        errors.extend(f'{relative}: {error}' for error in math_format_errors(text))
        normative = (relative.parts[0] in BOOK_SECTIONS and 'sources' not in relative.parts
                     and relative.name != 'PROGRESS.md')
        evidence = relative.is_relative_to('agents/tasks')
        if not evidence and re.search(r'\b[0-9a-fA-F]{16,64}\b', text):
            errors.append(f'Длинный служебный идентификатор: {relative}')
        if normative:
            forbidden = (r'\b(?:W\d{2}|P[1-8])\b|\b20\d{2}[-_]\d{2}[-_]\d{2}\b|'
                         r'\b\d+\s+(?:passed|failed|тестов|тестов\s+пройдено)\b|'
                         r'не заверш[её]н|планируется|осталось сделать|будет реализован')
            if re.search(forbidden, text, re.IGNORECASE):
                errors.append(f'План или отчёт внутри руководства: {relative}')
        prose = re.sub(r'```.*?```', '', text, flags=re.DOTALL)
        for match in pattern.finditer(prose):
            uri = urlsplit(match[1])
            if uri.scheme or uri.netloc or not uri.path or uri.path.startswith('/'):
                continue
            target = (path.parent / unquote(uri.path)).resolve()
            if project_source(target):
                if not re.fullmatch(r'\d{8}_[^/]+\.md', target.name):
                    errors.append(f'{relative}: Имя исходного документа: {match[1]}')
                continue
            if not target.exists() and not any(target.is_relative_to(source / 'articles') for source in source_roots):
                errors.append(f'{relative}: отсутствует {match[1]}')
    if errors:
        raise ValueError('2530_DOC_BOOK_INVALID: ' + '\n'.join(errors))
    return {'book': book or 'all', 'documents': len(chapters),
            'tutorials': len(entries(root)) if book in (None, 'planner') else 0}


def math_format_errors(text):
    """Формулы руководства — только отдельные блоки $$ с пустыми строками."""
    prose = re.sub(r'```.*?```|~~~.*?~~~|`+[^`\n]+`+', '', text, flags=re.DOTALL)
    errors = []
    outside_display = re.sub(r'^\$\$\s*\n.*?\n\$\$$', '', prose, flags=re.MULTILINE | re.DOTALL)
    if re.search(r'\\[()\[\]]', outside_display):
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
    for block in re.findall(r'\$\$(.*?)\$\$', prose, flags=re.DOTALL):
        for literal in re.finditer(r'\\(?:text|texttt|textrm|textbf|textit)\{([^{}]*)\}', block):
            if re.search(r'(?<!\\)(?:\\\\)*_', literal[1]):
                errors.append(r'В текстовой команде формулы экранируйте подчёркивание как \_ (требование KaTeX)')
    return list(dict.fromkeys(errors))


def check_katex(module, root=ROOT, *, book=None):
    """Проверить формулы настоящим KaTeX без сохранения HTML-страниц.

    module — путь к установленному для разработки пакету KaTeX или его JS-файлу.
    Node/KaTeX не нужны для обычной проверки структуры и Python-примеров.
    """
    blocks = []
    docs = root / 'docs'
    for path in sorted((docs if book is None else docs / book).rglob('*.md')):
        if path.is_relative_to(docs / 'personal') or 'sources' in path.relative_to(docs).parts:
            continue
        prose = re.sub(r'```.*?```|~~~.*?~~~|`+[^`\n]+`+',
                       lambda match: '\n' * match[0].count('\n'), path.read_text(), flags=re.DOTALL)
        for match in re.finditer(r'^\$\$\s*\n(.*?)\n\$\$$', prose, flags=re.MULTILINE | re.DOTALL):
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
        raise ValueError('2541_DOC_KATEX_INVALID: ' + '\n'.join(report['errors']))
    return {key: report[key] for key in ('katex_version', 'formulas')}


def check_examples(paths, root=ROOT):
    """Исполнить только явно помеченные самостоятельные примеры руководства."""
    pattern = re.compile(r'<!-- example: runnable ([a-z0-9_]+) -->\s*```python\n(.*?)\n```', re.DOTALL)
    checked = []
    for relative in paths:
        path = (root / 'docs' / relative).resolve()
        if (not path.is_relative_to(root / 'docs') or
                path.relative_to(root / 'docs').parts[0] not in BOOK_SECTIONS
                or 'sources' in path.relative_to(root / 'docs').parts):
            raise ValueError('2537_DOC_EXAMPLE_SCOPE: Примеры проверяются только в основном руководстве')
        blocks = pattern.findall(path.read_text())
        if not blocks:
            raise ValueError('2535_DOC_EXAMPLE_MISSING: Нет помеченных самостоятельных примеров: ' + relative)
        for name, code in blocks:
            namespace = {'__name__': '__documentation_example__'}
            exec(compile(code, str(path) + ':' + name, 'exec'), namespace)  # noqa: S102 - explicitly selected repository examples
            checked.append(str(path.relative_to(root)) + ':' + name)
    return checked


def main(book=None):
    parser = argparse.ArgumentParser(description=__doc__)
    if book == 'planner':
        parser.add_argument('--update-errors', action='store_true', help='Присвоить номера новым именам из ERRORS.md')
        parser.add_argument('--errors-base', metavar='REF', help='Сверить старые номера с коммитом или тегом Git')
    parser.add_argument('--update-tutorials', action='store_true')
    parser.add_argument('--katex-module', type=Path, help='Путь к локальному пакету KaTeX для проверки формул через Node')
    parser.add_argument('--examples', nargs='+', metavar='DOC', help='Проверить помеченные Python-примеры; пути относительно docs')
    args = parser.parse_args()
    if args.update_tutorials and book == 'app':
        parser.error('2545_DOC_TUTORIAL_OWNER: Tutorials belong to planner verification')
    if args.examples and book and any(not name.startswith(book + '/') for name in args.examples):
        parser.error('2536_DOC_EXAMPLE_OWNER: Example paths must belong to the selected book')
    if args.update_tutorials:
        (ROOT / 'docs/planner/TUTORIALS.md').write_text(tutorial_index())
    print(check(book=book))
    if book == 'planner':
        from scripts.checks.error_catalogue import baseline_codes, synchronize
        from scripts.checks.error_sources import check_sources
        codes = synchronize(ROOT, update=args.update_errors, baseline=baseline_codes(ROOT, args.errors_base),
                            check_sources=check_sources)
        print('Проверено кодов ошибок:', len(codes))
    if args.katex_module is not None:
        print('Проверка KaTeX:', check_katex(args.katex_module, book=book))
    if args.examples:
        checked = check_examples(args.examples)
        print('Проверены самостоятельные примеры:', len(checked))
        for example in checked:
            print(example)


if __name__ == '__main__':
    main()
