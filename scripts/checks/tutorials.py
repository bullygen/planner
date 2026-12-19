"""Общий список входов для книги, инвентаризации и проверки установленного planner."""

import json

SCENARIOS = {f'S{i:02}' for i in range(1, 10)}
REQUIRED = {'main.py', 'world.py', 'world_inputs.json', 'aps-project.json'}


def project_entry(relative):
    """Путь относительно tutorials."""
    parts = relative.parts
    return len(parts) == 3 and parts[0] == 'scenarios' and parts[1] in SCENARIOS and parts[2] == 'main.py'


def entries(root):
    folder = root / 'tutorials'
    return {path for path in folder.rglob('*.py') if path.name != '__init__.py'
            and (not path.is_relative_to(folder / 'scenarios') or project_entry(path.relative_to(folder)))}


def project_files(folder):
    """Включить также второй мир, дополнительные модули и локальные данные."""
    files = []
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder)
        if '__pycache__' in relative.parts or path.suffix in {'.pyc', '.pyo'}:
            continue
        if path.is_symlink():
            raise ValueError(f'В проекте {folder.name} нужна копия файла вместо ссылки: {relative}')
        if path.is_file():
            files.append(relative)
    required = REQUIRED.copy()
    if (folder / 'aps-project.json').is_file():
        descriptor = json.loads((folder / 'aps-project.json').read_text())
        required.update(descriptor.get('dependencies', []))
        for section in descriptor.get('sections', {}).values():
            if 'symbol' in section:
                required.add(section['symbol'].split(':', 1)[0])
        for generator in descriptor.get('generators', {}).values():
            required.update(generator.get('files', []))
            required.update(generator.get('data_files', []))
        for world in descriptor.get('physical_worlds', {}).values():
            required.update({f'{world}.py', f'{world}_inputs.json'})
    missing = required - {str(path) for path in files}
    if missing:
        raise ValueError(f'В проекте {folder.name} отсутствуют файлы: {", ".join(sorted(missing))}')
    return files


def project_issues(root):
    folder = root / 'tutorials/scenarios'
    if not folder.exists():
        return []
    actual = {p.name for p in folder.iterdir() if p.name != '__pycache__'}
    errors = []
    if actual != SCENARIOS:
        errors.append('В tutorials/scenarios нужны только S01–S09. Проверьте: ' + ', '.join(sorted(actual ^ SCENARIOS)))
    for code in sorted(SCENARIOS & actual):
        project = folder / code
        if project.is_symlink() or not project.is_dir():
            errors.append(f'Нужна папка проекта {code}')
            continue
        try:
            project_files(project)
        except ValueError as error:
            errors.append(str(error))
    return errors
