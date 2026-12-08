"""Read the same public world declarations from a shared project-local instrument file."""

import ast
from copy import deepcopy
from pathlib import Path
import re
from runpy import run_path

from planner.errors import PlannerError


def filename(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\.py", name):
        raise PlannerError("WORLD_SOURCE_INVALID", "Выберите Python-файл установки из этой папки")
    return name


def use(world, directory, name, parameters):
    if directory is None:
        raise PlannerError("WORLD_SOURCE_INVALID", "Укажите каталог файла мира с общей установкой")
    configure = run_path(str(Path(directory) / filename(name))).get("configure")
    if not callable(configure):
        raise PlannerError("WORLD_SOURCE_INVALID", "В файле установки нужна функция configure")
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
            raise PlannerError("WORLD_SOURCE_INVALID", "Укажите один файл общей установки")
        path = filename(call.args[0].value)
        if path not in files:
            raise PlannerError("WORLD_SOURCE_INVALID", "Добавьте файл установки к зависимостям проекта")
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
                "WORLD_SOURCE_INVALID", "Задайте configure(world, *, ...) с именованными параметрами"
            )
        values = {a.arg: default for a, default in zip(args.kwonlyargs, args.kw_defaults)}
        supplied = {arg.arg: arg.value for arg in call.keywords}
        if len(supplied) != len(call.keywords) or supplied.keys() - values.keys():
            raise PlannerError("WORLD_SOURCE_INVALID", "Проверьте параметры общей установки")
        values.update(supplied)
        if any(value is None for value in values.values()):
            raise PlannerError("WORLD_SOURCE_INVALID", "Заполните параметры общей установки")

        class Substitute(ast.NodeTransformer):
            def visit_Name(self, node):
                if node.id in values:
                    if not isinstance(node.ctx, ast.Load):
                        raise PlannerError(
                            "WORLD_SOURCE_INVALID", "Используйте параметры установки только для чтения"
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


def _surface_positions(model):
    rows = []
    for node in ast.walk(model):
        if not isinstance(node, ast.Dict):
            continue
        fields = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
        position = fields.get("position")
        if isinstance(position, (ast.List,ast.Name)) and "normal" in fields and ("area" in fields or "reflectivity" in fields):
            rows.append(position)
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
    return model, goals, name, exposure, _surface_positions(model)


def _replace(source, first, last, replacements):
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode()))
    data = source.encode()
    for node, value in sorted(replacements, key=lambda row: (row[0].lineno, row[0].col_offset), reverse=True):
        a, b = offsets[node.lineno - 1] + node.col_offset, offsets[node.end_lineno - 1] + node.end_col_offset
        data = data[:a] + value.encode() + data[b:]
    return "".join(data.decode().splitlines(keepends=True)[first - 1 : last])


def shared_telescope(files, worlds, *, previous=None):
    """Factor equal physical declarations of two telescopes, retaining separate geometry and exposure."""
    if len(worlds) != 2 or "telescope.py" in files:
        return
    paths = [stem + ".py" for stem in worlds.values()]
    shapes = [_geometry(files[path]) for path in paths]
    if not all(shapes):
        return
    left, right = shapes
    if len(left[-1]) != len(right[-1]):
        return
    differences = [(a, b) for a, b in zip(left[-1], right[-1]) if ast.dump(a) != ast.dump(b)]
    if not differences and previous:
        model=next((node for node in ast.walk(ast.parse(previous)) if isinstance(node,ast.Call)
                    and ast.unparse(node.func)=='world.model'),None)
        positions=_surface_positions(model) if model is not None else []
        indices=[i for i,position in enumerate(positions) if isinstance(position,ast.Name) and position.id=='panel_position_m']
        if len(indices)==1 and indices[0]<len(left[-1]):
            i=indices[0]
            differences=[(left[-1][i],right[-1][i])]
    if len(differences) != 1:
        return
    bodies = []
    wrappers = []
    for path, shape, position in zip(paths, shapes, differences[0]):
        source = files[path]
        model, goals, name, exposure, _ = shape
        names = [
            (n, "model_name")
            for stmt in (model, goals)
            for n in ast.walk(stmt)
            if isinstance(n, ast.Constant) and n.value == name.value
        ]
        body = _replace(
            source,
            model.lineno,
            goals.end_lineno,
            [*names, (exposure, "exposure"), (position, "panel_position_m")],
        )
        # Every free value needed by the extracted declarations must be an explicit template parameter.
        if {n.id for n in ast.walk(ast.parse("def configure():\n" + body)) if isinstance(n, ast.Name)} - {
            "world",
            "u",
            "model_name",
            "exposure",
            "panel_position_m",
        }:
            return
        bodies.append(body)
        replacement = (
            "    world.use(\n"
            + "        'telescope.py',\n"
            + f"        model_name={name.value!r},\n"
            + f"        panel_position_m={ast.get_source_segment(source, position)},\n"
            + f"        exposure={ast.get_source_segment(source, exposure)},\n    )\n"
        )
        lines = source.splitlines(keepends=True)
        wrappers.append("".join(lines[: model.lineno - 1]) + replacement + "".join(lines[goals.end_lineno :]))
    if bodies[0] != bodies[1]:
        return
    result = dict(zip(paths, wrappers))
    result["telescope.py"] = (
        "from astropy import units as u\n\n\n"
        "def configure(world, *, model_name, panel_position_m, exposure):\n" + bodies[0]
    )
    return result
