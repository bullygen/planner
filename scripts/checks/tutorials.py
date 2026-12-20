"""Общий список входов для книги, инвентаризации и проверки установленного planner."""

import ast

EXAMPLES = {f'S{i:02}' for i in range(1, 10)}
REQUIRED = {'main.py', 'world.py'}


def project_entry(relative):
    """Путь относительно tutorials."""
    parts = relative.parts
    return len(parts) == 3 and parts[0] == 'scenarios' and parts[1] in EXAMPLES and parts[2] == 'main.py'


def entries(root):
    folder = root / 'tutorials'
    return {path for path in folder.rglob('*.py') if path.name != '__init__.py'
            and (not path.is_relative_to(folder / 'scenarios') or project_entry(path.relative_to(folder)))}


def project_files(folder):
    """Проверить файлы и зависимости проекта без выполнения его Python-кода."""
    files = []
    for path in sorted(folder.iterdir()):
        if path.name == '__pycache__' and path.is_dir() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file() or path.suffix != '.py':
            raise ValueError(f'2458_BUILD_REFERENCE_FILE: В проекте {folder.name} нужны только файлы Python: {path.name}')
        files.append(path.relative_to(folder))
    required = REQUIRED.copy()
    main = folder / 'main.py'
    if main.is_file():
        try:
            tree = ast.parse(main.read_text())
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call):
                    continue
                name = ast.unparse(call.func)
                if name == 'load_world_project':
                    required.update(ast.literal_eval(arg) for arg in call.args[1:])
                elif isinstance(call.func, ast.Attribute) and call.func.attr == 'with_name' and call.args:
                    path = call.args[0]
                    if isinstance(path, ast.Constant) and str(path.value).endswith('.py'):
                        required.add(path.value)
                elif name == 'experiment':
                    for option in call.keywords:
                        if option.arg == 'dependencies':
                            required.update(ast.literal_eval(option.value))
        except (ValueError, SyntaxError, AttributeError, TypeError) as error:
            raise ValueError(f'2544_DOC_TUTORIAL_IMPORT: Проверьте подключение модулей в {folder.name}/main.py') from error
    missing = required - {str(path) for path in files}
    if missing:
        raise ValueError(f'2459_BUILD_REFERENCE_INCOMPLETE: В проекте {folder.name} отсутствуют файлы: {", ".join(sorted(missing))}')
    return files


def project_issues(root):
    folder = root / 'tutorials/scenarios'
    if not folder.exists():
        return []
    actual = {p.name for p in folder.iterdir() if p.name != '__pycache__'}
    errors = []
    if actual != EXAMPLES:
        errors.append('В tutorials/scenarios нужны только S01–S09. Проверьте: ' + ', '.join(sorted(actual ^ EXAMPLES)))
    for code in sorted(EXAMPLES & actual):
        project = folder / code
        if project.is_symlink() or not project.is_dir():
            errors.append(f'Нужна папка проекта {code}')
            continue
        try:
            project_files(project)
        except ValueError as error:
            errors.append(str(error))
    return errors
