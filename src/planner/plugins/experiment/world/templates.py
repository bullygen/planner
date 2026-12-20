"""Read the same public world declarations from a shared project-local instrument file."""

import ast
from copy import deepcopy
from pathlib import Path
import re
from runpy import run_path

from planner.errors import PlannerError


def filename(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\.py", name):
        raise PlannerError("WORLD_TEMPLATE_FILE", "Выберите Python-файл установки из этой папки")
    return name


def use(world, directory, name, parameters):
    if directory is None:
        raise PlannerError("WORLD_TEMPLATE_FILE", "Укажите каталог файла мира с общей установкой")
    configure = run_path(str(Path(directory) / filename(name))).get("configure")
    if not callable(configure):
        raise PlannerError("WORLD_TEMPLATE_FUNCTION", "В файле установки нужна функция configure")
    configure(world, **parameters)


def expanded(module, files):
    (function,) = [
        node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "make_world"
    ]
    result = []
    for statement in function.body:
        call = statement.value if isinstance(statement, ast.Expr) else None
        if not isinstance(call, ast.Call) or ast.unparse(call.func) != "world.use":
            result.append(statement)
            continue
        if len(call.args) != 1 or not isinstance(call.args[0], ast.Constant):
            raise PlannerError("WORLD_TEMPLATE_FILE", "Укажите один файл общей установки")
        path = filename(call.args[0].value)
        if path not in files:
            raise PlannerError("WORLD_TEMPLATE_FILE", "Добавьте файл установки к зависимостям проекта")
        (definition,) = [
            n for n in ast.parse(files[path]).body if isinstance(n, ast.FunctionDef) and n.name == "configure"
        ]
        args = definition.args
        if (
            [a.arg for a in args.args] != ["world"]
            or args.posonlyargs
            or args.vararg
            or args.kwarg
            or definition.decorator_list
        ):
            raise PlannerError(
                "WORLD_TEMPLATE_FUNCTION", "Задайте configure(world, *, ...) с именованными параметрами"
            )
        values = {a.arg: default for a, default in zip(args.kwonlyargs, args.kw_defaults)}
        supplied = {arg.arg: arg.value for arg in call.keywords}
        if len(supplied) != len(call.keywords) or supplied.keys() - values.keys():
            raise PlannerError("WORLD_TEMPLATE_ARGUMENTS", "Проверьте параметры общей установки")
        values.update(supplied)
        if any(value is None for value in values.values()):
            raise PlannerError("WORLD_TEMPLATE_ARGUMENTS", "Заполните параметры общей установки")

        class Substitute(ast.NodeTransformer):
            def visit_Name(self, node):
                if node.id in values:
                    if not isinstance(node.ctx, ast.Load):
                        raise PlannerError(
                            "WORLD_TEMPLATE_WRITE", "Используйте параметры установки только для чтения"
                        )
                    return deepcopy(values[node.id])
                return node

        for line in definition.body:
            if (
                isinstance(line, ast.Expr)
                and isinstance(line.value, ast.Constant)
                and isinstance(line.value.value, str)
            ):
                continue
            result.append(Substitute().visit(line))
    function.body = result
    return module


def _argument(call, name):
    return next((arg.value for arg in call.keywords if arg.arg == name), None)


def _surfaces(model):
    rows = []
    for node in ast.walk(model):
        if not isinstance(node, ast.Dict):
            continue
        fields = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
        position = fields.get("position")
        if isinstance(position, (ast.List, ast.Name)) and "normal" in fields and ("area" in fields or "reflectivity" in fields):
            rows.append((position, fields["normal"]))
    return rows


def _geometry(source):
    fn = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "make_world")
    calls = {
        n.value.func.attr: n
        for n in fn.body
        if isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Call)
        and isinstance(n.value.func, ast.Attribute)
        and ast.unparse(n.value.func.value) == "world"
        and n.value.func.attr in ("model", "goal_series")
    }
    if (
        set(calls) != {"model", "goal_series"}
        or fn.body.index(calls["goal_series"]) != fn.body.index(calls["model"]) + 1
    ):
        return None
    model, goals = calls["model"], calls["goal_series"]
    name = _argument(model.value, "name")
    if (
        not isinstance(name, ast.Constant)
        or ast.unparse(_argument(model.value, "kind") or ast.Constant(None)) != "'spacecraft'"
    ):
        return None
    exposure = _argument(goals.value, "exposure")
    if not exposure:
        return None
    # Keep local settings used by the telescope in the same scope as its model.
    start = fn.body.index(model)
    local = set()
    while start and isinstance(stmt := fn.body[start - 1], ast.Assign):
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name) or stmt.targets[0].id == 'world':
            break
        local.add(stmt.targets[0].id)
        start -= 1
    if any(isinstance(n, ast.Name) and n.id in local
           for stmt in fn.body[fn.body.index(goals) + 1:] for n in ast.walk(stmt)):
        return None
    return fn.body[start].lineno, local, model, goals, name, exposure, _surfaces(model)


def _replace(source, first, last, replacements):
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode()))
    # Replacing a multiline vector can change line numbers after the model.
    data = source.encode()[:offsets[last]]
    for node, value in sorted(replacements, key=lambda row: (row[0].lineno, row[0].col_offset), reverse=True):
        a, b = offsets[node.lineno - 1] + node.col_offset, offsets[node.end_lineno - 1] + node.end_col_offset
        data = data[:a] + value.encode() + data[b:]
    return data[offsets[first - 1]:].decode()


def shared_telescope(files, worlds, *, previous=None):
    """Factor equal physical declarations of two telescopes, retaining separate geometry and exposure."""
    if len(worlds) != 2 or "telescope.py" in files:
        return
    paths = [stem + ".py" for stem in worlds.values()]
    shapes = [_geometry(files[path]) for path in paths]
    if not all(shapes):
        return
    left, right = (shape[-1] for shape in shapes)
    if len(left) != len(right):
        return
    panel_keys = ("panel_position_m", "panel_normal")
    if previous:
        # Keep the same section when a board edit makes the two geometries identical.
        model = next((node for node in ast.walk(ast.parse(previous)) if isinstance(node, ast.Call)
                      and ast.unparse(node.func) == "world.model"), None)
        if not model:
            return
        old = _surfaces(model)
        indices = [i for i, (position, _) in enumerate(old)
                   if isinstance(position, ast.Name) and position.id == "panel_position_m"]
        if indices and ast.unparse(old[indices[0]][1]) != "panel_normal":
            panel_keys = ("panel_position_m",)
    else:
        indices = [i for i, pair in enumerate(zip(left, right))
                   if any(ast.dump(a) != ast.dump(b) for a, b in zip(*pair))]
    if len(indices) != 1 or indices[0] >= len(left):
        return
    parameters = ("model_name", *panel_keys, "exposure")
    bodies = []
    wrappers = []
    for path, shape in zip(paths, shapes):
        source = files[path]
        first, local, model, goals, name, exposure, surfaces = shape
        if local.intersection(parameters):
            return
        arguments = dict(zip(panel_keys, surfaces[indices[0]]))
        arguments["exposure"] = exposure
        names = [
            (n, "model_name")
            for stmt in (model, goals)
            for n in ast.walk(stmt)
            if isinstance(n, ast.Constant) and n.value == name.value
        ]
        names.extend((node, key) for key, node in arguments.items())
        body = _replace(source, first, goals.end_lineno, names)
        # Every free value needed by the extracted declarations must be an explicit template parameter.
        if {n.id for n in ast.walk(ast.parse("def configure():\n" + body)) if isinstance(n, ast.Name)} - {
            "world", "u", "deepcopy", *parameters, *local,
        }:
            return
        bodies.append(body)
        replacement = (
            "    world.use(\n"
            + "        'telescope.py',\n"
            + f"        model_name={name.value!r},\n"
            + "".join(f"        {key}={ast.get_source_segment(source, node)},\n" for key, node in arguments.items())
            + "    )\n"
        )
        lines = source.splitlines(keepends=True)
        wrappers.append("".join(lines[: first - 1]) + replacement + "".join(lines[goals.end_lineno :]))
    if bodies[0] != bodies[1]:
        return
    result = dict(zip(paths, wrappers))
    result["telescope.py"] = (
        ("from copy import deepcopy\n" if "deepcopy(" in bodies[0] else "")
        + "from astropy import units as u\n\n\n"
        f"def configure(world, *, {', '.join(parameters)}):\n" + bodies[0]
    )
    return result
