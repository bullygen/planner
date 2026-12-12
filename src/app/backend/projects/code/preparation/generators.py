"""Declared ownership of prepared inputs; execution remains an ordinary RunScript."""

from aps_app.projects.code.project_manifest import generator_error as fail, symbol


def selected(description, entrypoint):
    if 'generators' not in description:
        return None
    matches = [key for key, row in description['generators'].items() if row['entrypoint'] == entrypoint]
    if len(matches) != 1:
        fail('Точка входа задания не соответствует объявленному генератору', entrypoint=entrypoint)
    return matches[0]


def parameter_ids(description, identity):
    if identity is None:
        return list(description.get('parameters', {}))
    if identity not in description.get('generators', {}):
        fail('Генератор снимка отсутствует в текущем manifest', generator=identity)
    return description['generators'][identity]['parameters']


def signature(description, files, identity):
    from aps_app.projects.code.embedded import declaration
    from aps_app.projects.code.preparation.source import signature as preparation_signature
    row = description['generators'][identity]
    paths = [*row['files'], *row.get('data_files', [])]
    prepared = preparation_signature(description, files)
    entry = symbol(description['entrypoint'])[0]
    embedded = entry in paths and declaration(files[entry]) is not None
    return {'generator': identity, 'contract': row,
            'parameters': {key: description['parameters'][key] for key in row['parameters']},
            **({'manifest':prepared['manifest_hash']} if embedded else {}),
            'files': {path: prepared['files'][path] for path in paths}}


def matches_generator(description, files, original, original_files, identity):
    """Compare the generator after restoring only accepted, explicitly authored world lookups."""
    if description.get('physical_worlds'):
        from aps_app.projects.code.project_source import parse as parse_project, rebind
        accepted = original['sections']['program']['inputs']
        parsed = parse_project(description, files)
        names = {alias: accepted[alias]['entity'] if alias in accepted and alias in description['physical_worlds'] else name
                 for alias, name in parsed.bindings.items()}
        if names != parsed.bindings:
            restored = rebind(parsed, names)
            description, files = restored.manifest, restored.files
    return signature(description,files,identity) == signature(original,original_files,identity)
