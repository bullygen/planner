"""Structural port compatibility from declared metadata, never numerical inference."""


from planner.errors import error_code


def compatibility(source, target, types):
    incompatible, unknown = [], []
    sources, targets = source.get('types', []), target.get('types', [])
    if not sources or not targets:
        unknown.append({'field': 'type', 'message': 'Тип одной из сторон не описан'})
    elif 'object' not in targets:
        matches = [any(wanted in types.get(actual, {}).get('lineage', [actual]) for wanted in targets) for actual in sources]
        if 'object' in sources or any(name not in types for name in (*sources, *targets)):
            unknown.append({'field': 'type', 'message': 'Результат не имеет достаточно точного типа'})
        elif not any(matches):
            narrower = any(actual in types[wanted].get('lineage', [wanted]) for actual in sources for wanted in targets)
            if narrower:
                unknown.append({'field': 'type', 'message': 'Вход требует более узкого типа, чем гарантирует результат'})
            else:
                incompatible.append({'code': error_code('PORT_TYPE_INCOMPATIBLE'), 'field': 'type', 'source': sources, 'target': targets,
                                     'message': 'Тип результата не подходит для входа'})
        elif not all(matches):
            unknown.append({'field': 'type', 'message': 'Подходит только часть возможных типов результата'})
    for name in ('cardinality', 'unit', 'frame', 'time_scale'):
        required, provided = target.get(name), source.get(name)
        if required is None:
            continue
        if provided is None:
            unknown.append({'field': name, 'target': required, 'message': 'Требование входа нельзя подтвердить по метаданным'})
        elif provided != required:
            incompatible.append({'code': error_code('PORT_CONVERSION_REQUIRED'), 'field': name, 'source': provided, 'target': required,
                                 'message': 'Нужно явное преобразование; автоматического преобразования нет'})
    variants = target.get('format_variants', {})
    restrictions = [next((variants[base] for base in types.get(actual, {}).get('lineage', [actual]) if base in variants),
        target.get('formats', [])) for actual in sources] or [target.get('formats', [])]
    supplied = source.get('formats', [])
    for accepted in restrictions:
        if not accepted:
            continue
        if not supplied:
            unknown.append({'field': 'format', 'message': 'Формат результата не описан'})
        elif not set(supplied) & set(accepted):
            incompatible.append({'code': error_code('PORT_FORMAT_INCOMPATIBLE'), 'field': 'format', 'source': supplied, 'target': accepted, 'message': 'Формат результата не подходит'})
        elif not set(supplied) <= set(accepted):
            unknown.append({'field': 'format', 'message': 'Подходит только часть возможных форматов'})
    return {'status': 'INCOMPATIBLE' if incompatible else 'UNKNOWN' if unknown else 'COMPATIBLE',
        'diagnostics': incompatible + unknown,
        'unreported_context': [name for name in ('unit', 'frame', 'time_scale') if target.get(name) is None],
        'scope': 'declared-port-metadata', 'scientific_validation': False}
