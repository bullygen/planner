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
        raise ValueError(f'2510_CHECK_REGISTRY_REVISION: В {revision or "HEAD"} не найден {REGISTRY}. Выберите коммит с реестром.')
    return json.loads(result.stdout)


def synchronize(root, *, update=False, baseline=(), check_sources=None):
    registry = root / REGISTRY
    guide = root / 'docs/planner/architecture/ERRORS.md'
    entries = json.loads(registry.read_bytes())
    if not isinstance(entries, list) or not entries or not all(isinstance(k, str) and CODE.fullmatch(k) for k in entries):
        raise ValueError(f'2501_CHECK_REGISTRY_FORMAT: {REGISTRY}: нужен список кодов с четырьмя цифрами')
    known = {k[5:]: k for k in entries}
    numbers = [int(k[:4]) for k in entries]
    if len(known) != len(entries) or numbers != sorted(set(numbers)) or entries[0] != '0000_EXTERNAL_ERROR':
        raise ValueError(f'2504_CHECK_REGISTRY_ORDER: {REGISTRY}: проверьте уникальность имён, номера и их порядок')
    lines = guide.read_text(encoding='utf-8').splitlines(keepends=True)
    retired = [line.strip()[3:-1] for line in lines if line.startswith('- `') and line.rstrip().endswith('`')]
    if not all(CODE.fullmatch(key) for key in retired):
        raise ValueError('2506_CHECK_REGISTRY_RETIRED: ERRORS.md: укажите снятые коды с номерами')
    issued = entries + retired
    if len({k[:4] for k in issued}) != len(issued) or len({k[5:] for k in issued}) != len(issued):
        raise ValueError('2509_CHECK_REGISTRY_REUSED: Нельзя повторно использовать имя или номер')
    previous = set(baseline)
    if baseline and any(k[:4] <= baseline[-1][:4] and k not in previous for k in entries):
        raise ValueError(f'2508_CHECK_REGISTRY_RETIRED_NUMBER: {REGISTRY}: нельзя занять ранее снятый номер')
    if previous - set(issued):
        raise ValueError(f'2498_CHECK_REGISTRY_CHANGED: {REGISTRY}: нельзя менять ранее выданные коды')
    last = max(int(k[:4]) for k in issued)
    seen = {}
    for i, line in enumerate(lines):
        if not line.lstrip().startswith('|') or line.startswith(('| Код |', '| --- |')):
            continue
        row = ROW.fullmatch(line.rstrip())
        if not row:
            raise ValueError(f'2511_CHECK_REGISTRY_ROW: ERRORS.md:{i+1}: проверьте формат строки и имя ошибки')
        code, explanation = row.groups()
        name = code[5:] if CODE.fullmatch(code) else code
        if name in seen or not explanation.strip():
            raise ValueError(f'2499_CHECK_REGISTRY_DESCRIPTION: ERRORS.md: укажите одну причину и действие для {name}')
        if known.get(name, name) != code:
            raise ValueError(f'2503_CHECK_REGISTRY_NUMBER: ERRORS.md: проверьте номер {name}. Новое имя укажите без номера')
        seen[name] = i
    if missing := known.keys() - seen:
        raise ValueError('2502_CHECK_REGISTRY_MISSING: ERRORS.md: нет описаний для ' + ', '.join(sorted(missing)))
    pending = sorted(seen - known.keys())
    if set(pending).intersection(k[5:] for k in retired):
        raise ValueError('2507_CHECK_REGISTRY_RETIRED_NAME: Нельзя вновь добавить снятое имя')
    if pending and not update:
        raise ValueError('2505_CHECK_REGISTRY_PENDING: Выполните --update-errors для ' + ', '.join(pending))
    if last + len(pending) > 9999:
        raise ValueError('2500_CHECK_REGISTRY_EXHAUSTED: Четырёхзначные номера исчерпаны')
    new = {name: f'{i:04d}_{name}' for i, name in enumerate(pending, last + 1)}
    entries.extend(new.values())
    if check_sources:
        check_sources(root, entries)
    if new:
        for name, code in new.items():
            lines[seen[name]] = lines[seen[name]].replace(name, code, 1)
        guide.write_text(''.join(lines), encoding='utf-8')
        registry.write_text(json.dumps(entries, indent=2) + '\n', encoding='utf-8')
    return entries
