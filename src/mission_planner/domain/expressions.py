"""Ограниченный Python-подобный язык формул для браузерного редактора.

Формулы — данные: импорты, вызовы методов, атрибуты, comprehensions и exec
запрещены. Это позволяет редактировать физические правила, не загружая Python
из проекта. Вычисления работают только над явно переданным context.
"""

import ast
from functools import lru_cache
import math
import operator

from mission_planner.errors import PlannerError

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Lt: operator.lt,
       ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
       ast.Eq: operator.eq, ast.NotEq: operator.ne}
FUNCTIONS = {"min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "log": math.log, "exp": math.exp}


@lru_cache(maxsize=128)
def _expression_tree(source: str):
    """Ограниченный кэш синтаксиса; состояния/параметры задач в нём не хранятся."""
    if not isinstance(source, str) or not source.strip() or len(source) > 4096:
        raise PlannerError("EXPRESSION_INVALID", "Нужна непустая формула длиной до 4096 символов")
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as error:
        raise PlannerError("EXPRESSION_INVALID", "Неверный синтаксис формулы") from error
    if sum(1 for _ in ast.walk(tree)) > 256:
        raise PlannerError("EXPRESSION_INVALID", "Слишком сложная формула")
    allowed = {ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Subscript, ast.BinOp,
               ast.UnaryOp, ast.Not, ast.USub, ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.Call, *OPS}
    for node in ast.walk(tree):
        if (type(node) not in allowed
                or isinstance(node, ast.Constant) and type(node.value) not in (int, float, bool, str)
                or isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name)
                    or node.func.id not in FUNCTIONS or node.keywords)):
            raise PlannerError("EXPRESSION_INVALID", "Недопустимая конструкция формулы", node=type(node).__name__)
    return tree


def validate_expression(source: str):
    """Проверить всю грамматику, включая ветви, не достигнутые при коротком замыкании."""
    if not isinstance(source, str):
        raise PlannerError("EXPRESSION_INVALID", "Формула должна быть строкой")
    _expression_tree(source)


def expression_variables(source: str):
    """Вернуть имена входных величин, отличая их от разрешённых вызовов функций."""
    validate_expression(source)
    tree = _expression_tree(source)
    functions = {node.func for node in ast.walk(tree) if isinstance(node, ast.Call)}
    return frozenset(node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and node not in functions)


def evaluate_expression(source: str, context: dict):
    """Вычислить небольшое выражение с whitelist AST и конечным результатом."""
    tree = _expression_tree(source)

    def visit(node):
        """Рекурсивно интерпретировать только арифметику и предикаты."""
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, bool, str)):
            return node.value
        if isinstance(node, ast.Name) and node.id in context:
            return context[node.id]
        if isinstance(node, ast.Subscript):
            return visit(node.value)[visit(node.slice)]
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            left, right = visit(node.left), visit(node.right)
            if type(left) not in (int, float) or type(right) not in (int, float):
                raise PlannerError("EXPRESSION_INVALID", "Арифметика допускает только числа")
            return OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp):
            value = visit(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if isinstance(node.op, ast.USub) and type(value) in (int, float):
                return -value
        if isinstance(node, ast.BoolOp):
            return all(visit(v) for v in node.values) if isinstance(node.op, ast.And) else any(visit(v) for v in node.values)
        if isinstance(node, ast.Compare):
            left = visit(node.left)
            for op, right_node in zip(node.ops, node.comparators):
                if type(op) not in OPS:
                    break
                right = visit(right_node)
                if not OPS[type(op)](left, right):
                    return False
                left = right
            else:
                return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords:
            return FUNCTIONS[node.func.id](*(visit(arg) for arg in node.args))
        raise PlannerError("EXPRESSION_INVALID", "Недопустимая конструкция формулы", node=type(node).__name__)

    result = visit(tree)
    if isinstance(result, (int, float)) and not math.isfinite(result):
        raise PlannerError("EXPRESSION_INVALID", "Формула дала не конечное число")
    if not isinstance(result, (bool, int, float)):
        raise PlannerError("EXPRESSION_INVALID", "Результат должен быть числом или предикатом")
    return result
