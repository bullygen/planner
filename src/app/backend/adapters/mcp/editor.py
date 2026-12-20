"""Explicit IDE hand-off, immutable source edits and approved examples."""

from planner.errors import PlannerError

from .references import file_page, ref, text_page


def selection(c, selection_id, workspace=None):
    data = c.ws.selection(c.pid, c.user, workspace or c.key)
    if not selection_id or (data['selection'] or {}).get('selection_id') != selection_id:
        raise PlannerError('SELECTION_STALE', 'Повторите передачу выделения в IDE')
    return data


def file(c, path, revision):
    value = c.ws.read_file(*c.target, path, revision=revision)
    text = value.pop('text')
    value['ref'] = ref(c.pid, 'workspace', c.key, 'file', path)
    return value | text_page(text, c.offset, c.limit)


def replace(c, version, path, code_commit, sha256, before, after):
    current = c.ws.read_file(*c.target, path)
    if (version, code_commit, sha256) != (current['version'], current['code_commit'], current['sha256']):
        raise PlannerError('REVISION_CONFLICT', 'Перечитайте текущий файл в IDE', current_version=current['version'],
                           code_commit=current['code_commit'])
    text = current['text']
    if not before or before not in text or text.find(before) != text.rfind(before):
        raise PlannerError('WORKSPACE_REPLACEMENT_AMBIGUOUS', 'Фрагмент должен встречаться ровно один раз')
    return c.ws.save(*c.target, version=version, changes={path: text.replace(before, after, 1)}, request_key=c.request_id)


def tutorial(c, version, identifier, snapshot, path):
    book = c.state.reference_book
    document = book.read(identifier, snapshot=snapshot)
    if document.get('project_root'):
        result = c.ws.copy_tutorial(*c.target, version=version, book=book, identifier=identifier, snapshot=snapshot,
                                   directory=path or '', request_key=c.request_id)
        checksum = document['project_digest']
    else:
        if document['kind'] != 'tutorial':
            raise PlannerError('EXAMPLE_SELECTION_INVALID', 'Выберите открытый Python-урок')
        if path is None:
            path = document.get('project_entry_file') or identifier
            state = c.ws.read(*c.target)
            if path in state['files'] and not (state['empty_program'] and path == 'main.py'):
                raise PlannerError('WORKSPACE_PATH_EXISTS', 'Укажите свободный путь для копии урока')
        result = c.ws.save(*c.target, version=version, changes={path: document['content']}, request_key=c.request_id)
        checksum = document['sha256']
    return result | dict(origin=dict(id=identifier, snapshot=snapshot, sha256=checksum), execution_status='NOT_EXECUTED')


def output(c, job_id, name, offset, limit):
    path, media = c.ws.script_output(*c.target, job_id=job_id, name=name)
    return {'media_type': media, **file_page(path, offset, limit)}


def generator(c, **fields):
    state = c.ws.generator_state(*c.target, **fields)
    state['capabilities'] = sorted(c.scopes.intersection(state['capabilities']))
    if 'edit' not in state['capabilities']:
        state.update(full_edit=False, execution_editable=False)
    return state
