"""Check APS diagnostics without importing the application or its scientific providers."""
import ast
from itertools import product
from pathlib import Path
import re


_SOAP = 'external/spacecraft/soap_adapter/src'
_PYTHON = ('src/planner', 'src/app/backend', _SOAP, 'external/learning/decision_transformer', 'tutorials', 'scripts', 'deploy')
_CODES = {'code', 'error_code', 'reason_code', 'error'}
_NUMBERED = r'[0-9]{4}_[A-Z][A-Z0-9_]*'
_TOKEN = re.compile(rf'({_NUMBERED}(?=$|:\s|:$)|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?=:\s|:$))')
_SYMBOL = re.compile(r'(?:[0-9]+_)?[A-Z][A-Z0-9_]*')

# Finite substitutions at the error_code call sites. Do not register runtime provider names.
_VALUES = {
    "report['status']": ('NOT_DELIVERED', 'UNKNOWN', 'LATE'),
    'name.upper()': ('ENERGY', 'STORAGE'),
    'result.status': ('INPUT_INVALID', 'INFEASIBLE', 'FAILED', 'TIMEOUT', 'CANCELLED', 'UNKNOWN'),
}


def _names(node, *, part=False):
    if isinstance(node, ast.IfExp):
        yield from _names(node.body, part=part)
        yield from _names(node.orelse, part=part)
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.lineno, node.value
    elif isinstance(node, ast.JoinedStr) or isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        terms = node.values if isinstance(node, ast.JoinedStr) else (node.left, node.right)
        for parts in product(*(_names(term, part=True) for term in terms)):
            yield node.lineno, ''.join(s for _, s in parts)
    elif isinstance(node, ast.FormattedValue):
        yield from _names(node.value, part=True)
    elif part:
        for value in _VALUES.get(ast.unparse(node), ()):
            yield node.lineno, value


def _numbered_message(message, tree, seen=()):
    if isinstance(message, ast.BinOp) and isinstance(message.op, ast.Add):
        return _numbered_message(message.left, tree, seen)
    if isinstance(message, ast.IfExp):
        return _numbered_message(message.body, tree, seen) and _numbered_message(message.orelse, tree, seen)
    # Keep argparse exit status and the native RuntimeError and OSError types.
    if isinstance(message, ast.JoinedStr) and message.values:
        message = message.values[0]
        if isinstance(message, ast.FormattedValue):
            message = message.value
    if isinstance(message, ast.Constant) and isinstance(message.value, str):
        return bool(re.match(_NUMBERED + r':\s', message.value))
    if isinstance(message, ast.Call) and getattr(message.func, 'id', '') == 'str' and message.args:
        message = message.args[0]
        if isinstance(message, ast.Name) and any(
                isinstance(block, ast.ExceptHandler) and block.name == message.id
                and block.lineno < message.lineno <= block.end_lineno for block in ast.walk(tree)):
            return True  # Forwarding the caught error verbatim, e.g. parser.error(str(error)).
    if isinstance(message, ast.BoolOp) and isinstance(message.op, ast.Or):
        return all(_numbered_message(v, tree, seen) for v in message.values)
    if isinstance(message, ast.Name) and message.id not in seen:
        values = [n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and n.lineno < message.lineno
                  and any(isinstance(t, ast.Name) and t.id == message.id for t in n.targets)
                  and not (isinstance(n.value, ast.Constant) and n.value.value is None)]
        return bool(values) and all(_numbered_message(v, tree, (*seen, message.id)) for v in values)
    return (isinstance(message, ast.Call) and getattr(message.func, 'id', '') in {'PlannerError', 'error_code'}
            and bool(message.args) and isinstance(message.args[0], ast.Constant))


def _public_messages(tree):
    # A local rejection handled by the solver is not itself a public diagnostic.
    caught = {inner for block in ast.walk(tree) if isinstance(block, ast.Try)
              for handler in block.handlers if handler.type
              for statement in block.body for inner in ast.walk(statement)
              if isinstance(inner, ast.Raise) and isinstance(inner.exc, ast.Call)
              and any(isinstance(t, ast.Name) and t.id in {getattr(inner.exc.func, 'id', ''), 'Exception', 'BaseException'}
                      for t in ast.walk(handler.type))}
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node not in caught:
            call = node.exc
            kind = getattr(call.func, 'id', '')
            if kind == 'SystemExit':
                if not call.args or not isinstance(call.args[0], (ast.Constant, ast.JoinedStr, ast.BinOp)):
                    continue  # main() and process exit codes do not define messages.
                if isinstance(call.args[0], ast.Constant) and not isinstance(call.args[0].value, str):
                    continue
            elif kind not in {'ValueError', 'RuntimeError', 'FileNotFoundError', 'FileExistsError',
                              'TimeoutError', 'KeyError', 'ImportError', 'TypeError', 'PermissionError'}:
                continue
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'error' and (
                isinstance(node.func.value, ast.Name) and node.func.value.id == 'parser'):
            call = node
        else:
            continue
        if not call.args or not _numbered_message(call.args[0], tree):
            yield node.lineno


def _python(path, *, public=True):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    if public:
        for line in _public_messages(tree):
            yield line, None, True
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            token = _TOKEN.match(node.value)
            if token:
                yield node.lineno, token[1], True
        if isinstance(node, ast.Call):
            function = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
            direct = function not in {'PlannerError', 'RemoteError', 'validate_science_data', 'error_code', 'check_cycles'}
            fields = [kw.value for kw in node.keywords if kw.arg in _CODES]
            if function in {'PlannerError', 'RemoteError', 'error_code', 'SoapAdapterError', 'make_issue',
                            '_issue', 'OutsideDomain', 'fail', 'fallback'}:
                fields.extend(node.args[:1])
            elif function == 'step_arguments':
                fields.extend(node.args[2:3])
                direct = False
            elif function == 'check_cycles':
                fields.extend(node.args[1:2])
        elif isinstance(node, ast.Dict):
            direct = True
            fields = [v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value in _CODES]
        else:
            continue
        for field in fields:
            for line, name in _names(field):
                if _SYMBOL.fullmatch(name):
                    yield line, name, direct


def _soap(path):
    for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        match = re.match(r'^\|\s*([^|]+?)\s*\|\s*`', text)
        if not match or match[1] in ('—', '-'):
            continue
        # Native numeric codes are transported in source_code, outside APS numbering.
        if not match[1][0].isdigit():
            yield line, match[1], False


def _shell(path):
    for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        for token in re.finditer(r"""['"](""" + _NUMBERED + r""")(?=['"]|:\s)""", text):
            yield line, token[1], True
        if text.strip().startswith('fail()'):
            continue  # The function writes its argument, checked below at every call.
        for output in re.finditer(r"""\bfail\s+['"]([^'"\n]*)""", text):
            if not re.match(_NUMBERED + r':\s', output[1]):
                yield line, None, True
        for output in re.finditer(r"""\b(?:echo|printf)\s+['"]([^'"\n]*)['"][^;]*?>&2""", text):
            if not re.match(_NUMBERED + r':\s', output[1]):
                yield line, None, True


def _client(path):
    # APS receipts only. Node's error.code and the job status use different namespaces.
    text = path.read_text(encoding='utf-8')
    pattern = r"\b(?:errorName|error\.body\.code[^\n;]*?)\s*[!=]==?\s*['\"]([A-Z][A-Z0-9_]+)['\"]"
    for token in re.finditer(pattern, text):
        yield text.count('\n', 0, token.start(1)) + 1, token[1], False
    for token in re.finditer(r"""\bthrow\s+(?:new\s+)?(?:Error|TypeError|RangeError)\s*\(\s*['"`]""", text):
        if not re.match(_NUMBERED + r'(?=:\s)', text[token.end():]):
            yield text.count('\n', 0, token.start()) + 1, None, True
    for group in re.finditer(r'\[([^][;]+)\]\.includes\(errorName\)', text):
        for token in re.finditer(r"""['"]([A-Z][A-Z0-9_]+)['"]""", group[1]):
            yield text.count('\n', 0, group.start(1) + token.start(1)) + 1, token[1], False
    for token in re.finditer(rf"""['"`]({_NUMBERED})(?=['"`]|:\s)""", text):
        yield text.count('\n', 0, token.start(1)) + 1, token[1], True


def check_sources(root: Path, catalogue: list[str]) -> None:
    numbered = set(catalogue)
    symbols = {key[5:]: key for key in catalogue}
    missing = set()
    used = set()

    def check(path, records):
        for line, name, direct in records:
            if name is None:
                missing.add((path.relative_to(root), line, 'Укажите код отказа через PlannerError или error_code'))
                continue
            if name in numbered or not direct and name in symbols:
                used.add(symbols.get(name, name))
                continue
            reason = 'нужен ' + symbols[name] if name in symbols else 'нет такого кода в справочнике'
            missing.add((path.relative_to(root), line, f'{name} — {reason}'))

    for directory in _PYTHON:
        for path in (root / directory).rglob('*.py'):
            if 'build' not in path.relative_to(root).parts:
                check(path, _python(path))
    for path in (root / 'deploy').rglob('*.sh*'):
        if path.name.endswith(('.sh', '.sh.in')):
            check(path, _shell(path))
    soap = root / _SOAP / 'soap_adapter/STATUS_CODES.md'
    if soap.is_file():
        check(soap, _soap(soap))
    for directory in ('src/app/ide_extension', 'src/app/web/src'):
        for path in (root / directory).rglob('*'):
            if path.suffix in {'.cjs', '.ts', '.tsx', '.js'} and 'node_modules' not in path.parts:
                check(path, _client(path))
    if missing:
        raise ValueError('2292_CHECK_DIAGNOSTIC_SOURCE_INVALID: ' + '\n'.join(f'{path}:{line}: {message}' for path, line, message in sorted(missing)))

    if unused := numbered - used:
        raise ValueError('2293_CHECK_DIAGNOSTIC_UNUSED: Нет источников диагностики: ' + ', '.join(sorted(unused)))
