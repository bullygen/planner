"""Resolve Module.use on an explicit model without importing anything named by project source."""
import ast
import sys

from planner.domain import ExperimentIntent
from planner.errors import PlannerError


def _invalid(message):
    raise PlannerError('WORLD_PROVIDER_DECLARATION', message)


def _provider(tree, variable):
    from planner.runtime.extensions import _plugin_entries
    from planner.runtime.registry import registry_scope
    from planner.runtime.engines.functional_modules import Module

    imports = [(stmt.module, item.name) for stmt in tree.body
               if isinstance(stmt, ast.ImportFrom) and not stmt.level
               for item in stmt.names if (item.asname or item.name) == variable]
    if len(imports) != 1:
        _invalid('Выберите модуль через from пакет import имя из установленного расширения')
    package, symbol = imports[0]
    if not any(point.module == package for point in _plugin_entries()):
        _invalid(f'Установите поставщик {package} с точкой входа planner.plugins')
    # Only the trusted plugin registry may load packages. Never getattr on a user-supplied path.
    with registry_scope() as registry:
        provider = sys.modules.get(package)
        selected = vars(provider).get(symbol) if provider else None
        if type(selected) is Module and any(getattr(engine, 'module', None) is selected
                                            for engine in registry.engines.values()):
            return selected
    _invalid(f'Проверьте регистрацию модуля {symbol} в пакете {package}')


def _model(call, project, owner):
    if (isinstance(call, ast.Call) and ast.unparse(call.func) == owner + '.get_item'
            and len(call.args) == 1 and not call.keywords and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, str)):
        item = project.get_item(call.args[0].value)
        if isinstance(item, ExperimentIntent):
            return item
        _invalid('Сначала объявите модель, для которой выбираете модуль')
    return None


def selection(tree, stmt, project, targets, names, *, owner='world.project'):
    """Recognize only named local models and calls to a registered functional module."""
    if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
        target = _model(stmt.value, project, owner)
        if target is None:
            return False
        key = stmt.targets[0].id
        if key in targets or key in names or key == owner.split('.')[0]:
            _invalid('Выберите отдельное имя для модели')
        targets[key] = target
        return True
    call = stmt.value if isinstance(stmt, ast.Expr) else None
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'use'
            and isinstance(call.func.value, ast.Name) and call.func.value.id != owner.split('.')[0]):
        return False
    if len(call.args) != 1 or call.func.value.id in names or call.func.value.id in targets:
        _invalid('Укажите модель первым аргументом метода use')
    arg, = call.args
    intent = targets.get(arg.id) if isinstance(arg, ast.Name) else _model(arg, project, owner)
    if intent is None:
        _invalid(f"Выберите вход через {owner}.get_item('имя модели')")
    options = {}
    for kw in call.keywords:
        if not kw.arg or kw.arg in options:
            _invalid('Задайте параметры модуля по имени')
        try:
            options[kw.arg] = ast.literal_eval(kw.value)
        except (ValueError, TypeError):
            _invalid('Задайте значения параметров модуля явно')
    _provider(tree, call.func.value.id).use(intent, **options)
    return True
