"""Issue stable APS error numbers from the explanations in the planner guide."""

import json
import re
import subprocess

REGISTRY = 'src/planner/error_codes.json'
CODE = re.compile(r'[0-9]{4}_[A-Z][A-Z0-9_]*')
ROW = re.compile(r'\| `((?:[0-9]{4}_)?[A-Z][A-Z0-9_]*)` \| (.*) \|')


def baseline_codes(root, revision=None):
    """Use the last commit locally, or a release ref in CI. Source archives have no Git history."""
    if not revision and not (root / '.git').exists():
        return []
    result = subprocess.run(['git', 'show', '--no-textconv', '--end-of-options',
                             (revision or 'HEAD') + ':' + REGISTRY], cwd=root, capture_output=True)
    if result.returncode:
        raise ValueError(f'В {revision or "HEAD"} не найден {REGISTRY}. Выберите коммит с реестром.')
    return json.loads(result.stdout)


def synchronize(root, *, update=False, baseline=(), check_sources=None):
    registry = root / REGISTRY
    guide = root / 'docs/planner/architecture/ERRORS.md'
    entries = json.loads(registry.read_bytes())
    if not isinstance(entries, list) or not entries or not all(isinstance(k, str) and CODE.fullmatch(k) for k in entries):
        raise ValueError(f'{REGISTRY}: нужен список кодов с четырьмя цифрами')
    known = {k[5:]: k for k in entries}
    numbers = [int(k[:4]) for k in entries]
    if len(known) != len(entries) or numbers != sorted(set(numbers)) or entries[0] != '0000_EXTERNAL_ERROR':
        raise ValueError(f'{REGISTRY}: проверьте уникальность имён, номера и их порядок')
    if entries[:len(baseline)] != list(baseline):
        raise ValueError(f'{REGISTRY}: нельзя менять ранее выданные коды')

    lines = guide.read_text(encoding='utf-8').splitlines(keepends=True)
    seen = {}
    for i, line in enumerate(lines):
        if not line.lstrip().startswith('|') or line.startswith(('| Код |', '| --- |')):
            continue
        row = ROW.fullmatch(line.rstrip())
        if not row:
            raise ValueError(f'ERRORS.md:{i+1}: проверьте формат строки и имя ошибки')
        code, explanation = row.groups()
        name = code[5:] if CODE.fullmatch(code) else code
        if name in seen or not explanation.strip():
            raise ValueError(f'ERRORS.md: укажите одну причину и действие для {name}')
        if known.get(name, name) != code:
            raise ValueError(f'ERRORS.md: проверьте номер {name}. Новое имя укажите без номера')
        seen[name] = i
    if missing := known.keys() - seen:
        raise ValueError('ERRORS.md: нет описаний для ' + ', '.join(sorted(missing)))
    pending = sorted(seen - known.keys())
    if pending and not update:
        raise ValueError('Выполните --update-errors для ' + ', '.join(pending))
    if numbers[-1] + len(pending) > 9999:
        raise ValueError('Четырёхзначные номера исчерпаны')
    new = {name: f'{i:04d}_{name}' for i, name in enumerate(pending, numbers[-1] + 1)}
    entries.extend(new.values())
    if check_sources:
        check_sources(root, entries)
    if new:
        for name, code in new.items():
            lines[seen[name]] = lines[seen[name]].replace(name, code, 1)
        guide.write_text(''.join(lines), encoding='utf-8')
        registry.write_text(json.dumps(entries, indent=2) + '\n', encoding='utf-8')
    return entries
