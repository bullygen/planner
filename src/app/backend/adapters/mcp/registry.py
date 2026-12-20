"""The only public command schemas and the private, versioned operation table."""

from functools import cache, partial
from typing import Literal

from aps_app.projects import calendar
from aps_app.projects.results import context
from pydantic import TypeAdapter, ValidationError

from . import editor, jobs, ledger, project
from .references import invalid

COMMANDS = {
    'get_context': ('project_id? branch_id? selection_id? cursor?', 'Projects, permissions, current revision and refs.'),
    'search': ('query scope? ref? cursor? limit? op? args?', 'Find data or use scope=operations to discover op and schema_ref.'),
    'read': ('ref cursor? limit? op? args?', 'Read an object or one operation card by schema_ref.'),
    'write': ('ref request_id op? args?', 'Edit at the specified version. Use a fresh request_id per change.'),
    'validate': ('ref op? args?', 'Check code, ports or inputs without execution.'),
    'execute': ('ref request_id args?', 'Queue a bounded isolated trial of a saved IDE script.'),
    'submit': ('ref request_id op? args?', 'Queue an immutable revision.'),
    'monitor': ('ref cursor? limit? op? args?', 'Read queue, status, receipts, output or logs.'),
    'cancel': ('ref request_id', 'Request cancellation using a versioned run ref. Check actual state.'),
    'query': ('ref op? args? cursor? limit?', 'Inspect results, schedule or comparisons.'),
    'display': ('ref args?', 'Get an authorized link to an APS view.'),
}
MUTATIONS = {'write', 'execute', 'submit', 'cancel'}
RULES = {
    'write.replace': 'Match one nonempty literal. Use version, SHA-256 and code_commit from the same file.',
    'write.files': 'Map relative paths to full text. Confirm deletion in the IDE. Version is mandatory.',
    'write.workspace': 'Supply the chosen branch revision. A prepared_object selects its existing preparation.',
    'write.workflow_apply': 'Use entity.name and bindings from validate. This changes the accepted revision.',
    'write.article': 'base_commit=null only on creation. Use current head for updates. subject may be null.',
    'read.article_draft': 'Pin expected_current_commit while paging the current side.',
    'write.merge_apply': 'Resolve conflicts by file. The target revision must still be current.',
    'write.input': 'Use replace_sha256 to replace. 1 MiB per request, larger files via APS.',
    'write.schedule': 'Either changes with optional movable, or UTF-8 content alone. No automatic check or repair.',
    'validate.ports': 'Exactly one source_operation or source_entity {branch_id, revision, object_name}.',
    'submit.workspace': 'Use workspace_version returned after applying the program. No unaccepted changes.',
    'submit.script': 'Use script_request and workspace_version from the accepted declaration. Isolated worker only.',
    'monitor.receipt': 'Use the request_id as key. Pass job_id only for a control receipt.',
    'monitor.job': 'Choose outputs then window with step, variant and optional time range in seconds, or result=true.',
    'display.link': 'Use a job for table, gantt and analysis, a workspace or file for ide, branch for graph, document for document. Returns a link only.',
    'write.run_state': 'Read the job version from monitor. Pause or resume only. For cancellation use cancel.',
    'read.selection': 'Use only selection_id supplied by the operator. Check current before editing.',
    'write.configuration': 'Supply one complete entity and its base_revision. Use read.catalogue for its installed schema.',
    'query.schedule_view': 'baselines needs dataset. For series discover fields first. Times are seconds from epoch.',
    'query.value': 'Omit path for step statuses. Select a step for metric pointers and units. Supply its JSON Pointer for a scalar.',
    'read.analysis_inputs': 'Aliases to {filename,sha256} or results {job_id,revision,step,variant} or {manual_schedule,revision}.',
    'write.script': 'Declare files, entrypoint, inputs and outputs. No execution. Network must be none.',
    'execute.trial': 'Use accepted script_request and pinned inputs. No network. Max 1 CPU, 30 s, 512 MiB RAM/disk, 4 MiB logs, 1 simulator call.',
    'query.metric': '2..50 jobs in this project. Same step, JSON Pointer, published unit, format and time scale. Mean excludes missing values.',
}


def schema(fields):
    props = {k.rstrip('?'): {'type': {'args': 'object', 'limit': 'integer'}.get(k.rstrip('?'), 'string')} for k in fields.split()}
    required = [k for k in fields.split() if not k.endswith('?')]
    return dict(type='object', properties=props, additionalProperties=False, **({'required': required} if required else {}))


adapter = cache(TypeAdapter)


def checked(fields, values):
    if extra := values.keys() - fields.keys():
        invalid(min(extra)[:80], 'known field', 'unexpected')
    result = {}
    for key, spec in fields.items():
        optional = isinstance(spec, tuple)
        kind = spec[0] if optional else spec
        if key not in values:
            if not optional:
                invalid(key, 'required', 'missing')
            result[key] = spec[1]
            continue
        try:
            result[key] = adapter(kind).validate_python(values[key], strict=True)
        except ValidationError:
            invalid(key, str(kind), type(values[key]).__name__)
    return result


def describe(kind):
    item = adapter(kind).json_schema()
    if 'anyOf' in item:
        item = item['anyOf'][0]
        return item.get('enum', item.get('type', 'object')) if 'enum' in item else item['type'] + '?'
    return item.get('enum', item.get('type', 'object'))


def card(op, rule, *, detail=False):
    required, optional = {}, {}
    properties = {}
    for field, spec in rule['fields'].items():
        if isinstance(spec, tuple):
            kind, default = spec
            optional[field] = [describe(kind), default]
        else:
            kind = spec
            required[field] = describe(kind)
        if detail:
            properties[field] = adapter(kind).json_schema()
    name = op.rsplit('.', 1)[0]
    result = dict(op=op, version=1, ref=rule['kind'], permission=rule['permission'],
                  effect=rule['summary'], required=required, result=' '.join(rule['result'].split()[:10]))
    if optional:
        result['optional'] = optional
    if rule['kind'] == 'file':
        result['bound'] = 'A file ref supplies path.'
    if name in RULES:
        result['constraints'] = RULES[name]
    if rule['command'] in MUTATIONS:
        result['request_id'] = 'unique, 1..80 [A-Za-z0-9_.:-]'
    if rule['paging'] != 'json':
        result['page'] = {'unit': rule['paging'], 'default': rule['page']}
    if detail:
        result['input'] = dict(type='object', required=list(required), properties=properties, additionalProperties=False)
        result['output'] = dict(type='object', properties={key: output_field(key) for key in rule['result'].split() if key.isidentifier()})
        if rule['paging'] == 'json' and rule['command'] not in MUTATIONS | {'validate', 'display'}:
            result['page'] = {'unit': 'json', 'default': rule['page'], 'max': 32768,
                            'join': 'Concatenate content before decoding, compare sha256 across pages.'}
        result['defaults'] = {k: v[1] for k, v in optional.items()}
    return result


def output_field(key):
    if key in ('projects', 'branches', 'entries', 'pages', 'revisions', 'reviews', 'commits', 'jobs', 'runs', 'results', 'examples', 'warnings', 'affected', 'source_files', 'scopes', 'synchronized_files', 'values'):
        return {'type': 'array'}
    if key in ('version', 'workspace_version', 'total', 'count', 'size_bytes', 'offset', 'total_chars'):
        return {'type': 'integer'}
    if key in ('truncated', 'can_upload', 'stopped', 'accepted', 'switched', 'protected', 'is_branch_owner', 'reused', 'trial', 'current', 'can_edit', 'is_owner', 'requires_preparation', 'execution_editable', 'full_edit'):
        return {'type': 'boolean'}
    if key.endswith(('_ref', '_id', '_commit', '_sha256')) or key in ('id', 'title', 'status', 'sha256', 'path', 'url', 'revision', 'content', 'base64', 'command', 'unit', 'time_scale', 'step', 'queue_url'):
        return {'type': ['string', 'null']}
    if key in ('entity', 'bindings', 'source_map', 'statistics', 'access', 'manifest', 'origin', 'diff'):
        return {'type': 'object'}
    return {}


def example(op, rule, project):
    command = rule['command']
    kind = rule['kind']
    target = 'aps://account' if kind == 'account' else 'aps://projects/' + project
    if kind in ('branch', 'job', 'workspace', 'file'):
        target += {'branch': '/branch/main', 'job': '/job/42/version/1', 'workspace': '/workspace/abc', 'file': '/workspace/abc/file/main.py'}[kind]
    if command == 'display':
        target += '/branch/main'
    if command == 'get_context':
        return {'command': command, 'arguments': {'project_id': project}}
    body = {'ref': target}
    if command == 'search':
        body['query'] = ''
    if command not in ('cancel', 'display', 'execute'):
        body['op'] = op
    if command in MUTATIONS:
        body['request_id'] = 'example-1'
    values = {'path': 'main.py', 'graph_name': 'experiment', 'before': 'seed=2', 'after': 'seed=3', 'changes': {'main.py': '# analysis'},
            'version': 1, 'sha256': '0' * 64, 'code_commit': '1' * 40, 'base_commit': None, 'revision': 'abc', 'base_revision': 'abc',
            'expected_version': 1, 'step': 'estimate', 'unit': 'Jy', 'action': 'pause', 'branch_id': 'lab'}
    params = {}
    for key, spec in rule['fields'].items():
        if isinstance(spec, tuple):
            continue
        shape = adapter(spec).json_schema()
        sample = shape.get('enum', [{'object': {}, 'array': [], 'integer': 1, 'number': 1.0}.get(shape.get('type'), 'example')])[0]
        params[key] = values.get(key, sample)
    if command == 'display':
        params['view'] = 'graph'
    if op == 'validate.ports.v1':
        params.update(source_operation='schedule', target_operation='check')
    if op == 'write.replace.v1':
        params.pop('path', None)
    if op == 'write.schedule.v1':
        params['changes'] = []
    if op in ('query.schedule_preview.v1', 'query.schedule_export.v1'):
        params['changes'] = []
    if op in ('query.metric.v1', 'query.value.v1'):
        params.update(path='/metrics/line_amplitude_sigma_jy', step='estimate')
        if op == 'query.metric.v1':
            params['other_refs'] = ['aps://projects/' + project + '/job/43']
    if params:
        body['args'] = params
    return {'command': command, 'arguments': body}


def catalogue(state):
    p, w, d = state.project_service, state.workspaces, state.documentation
    operations = {}

    def add(identity, kind, handler, summary, terms, result, /, *, permission='read', custom=False, paging='json', page=32768, **fields):
        command, mode = identity.split('.')
        if command == 'write':
            result += ' diff affected'
        elif command in ('submit', 'execute'):
            result += ' run_id snapshot_id run_ref queue_url'
        operations[identity + '.v1'] = dict(command=command, mode=mode, handler=handler, kind=kind, summary=summary,
            terms=(terms + ' ' + summary + ' ' + mode.replace('_', ' ')).casefold(), result=result, fields=fields,
            permission=permission, custom=custom, paging=paging, page=page)

    add('get_context.branch', 'project', project.context, 'Активная программа и доступные режимы',
        'current branch context контекст', 'revision branch_ref workspace_ref access active_workflow branch_id branches current files ide is_branch_owner project_id project_ref protected selection workspace_id', custom=True,
        branch_id=(str, 'main'), selection_id=(str | None, None))
    add('search.branches', 'project', p.list_branches, 'Ветви выбранного проекта',
        'list branches ветки', 'branches next_after', page=30, paging='after',
        after=(str, ''))
    add('read.revisions', 'project', p.history, 'История ревизий ветви',
        'revision history log версии', 'revisions next_revision', page=20, paging='revision',
        revision=str)
    add('query.revision_diff', 'project', p.compare_revisions, 'Сравнение двух ревизий',
        'compare revisions diff сравнить версии', 'changes after before next_offset', page=25, paging='rows',
        before=str, after=str)
    add('search.catalogue', 'project', project.catalogue, 'Установленные контракты операций',
        'installed catalogue plugins operations ports плагины операции', 'catalog_digest operations scientific_readiness total offset', page=20, custom=True, paging='rows')
    add('search.docs', 'project', project.documents, 'Справка, исходники, уроки и статьи проекта',
        'search docs symbols tutorials уроки документация функции', 'entries pages snapshot offset planner_version source_commit source_dirty total tutorial_execution', page=20, custom=True, paging='rows',
        source=(Literal['reference', 'project'], 'reference'))
    add('read.document', 'project', project.document, 'Точное содержимое по источнику и версии',
        'read document tutorial source article урок статья справка', 'content sha256 book commit description execution_status generated_contract head id imports kind links next_offset offset path planner_version project_digest project_entry_file project_files project_root review_required size_bytes snapshot source_commit subject title total_chars truncated', page=16384, custom=True, paging='text',
        identifier=str, source=(Literal['reference', 'project'], 'reference'), revision=(str | None, None))
    add('read.article_history', 'project', d.history, 'История статьи',
        'article history changes статьи', 'head path revision versions next_offset', page=20, paging='rows',
        path=str, revision=(str | None, None))
    add('write.article', 'project', d.save, 'Сохранить статью с проверкой Git head',
        'save article document commit сохранить статью', 'commit current_commit draft_id error_code status sync_status', permission='docs.edit',
        path=str, base_commit=str | None, markdown=str, subject=str | None)
    add('read.article_draft', 'project', project.article, 'Личное трёхстороннее сравнение статьи',
        'article draft conflict compare конфликт', 'base_commit content current_commit draft_id part path next_offset offset sha256 status total_chars truncated', page=16384, custom=True, paging='text',
        draft_id=str, part=Literal['base', 'current', 'proposed'], expected_current_commit=(str | None, None))
    add('write.workspace', 'branch', project.open_editor, 'Открыть личную IDE',
        'open workspace IDE editor открыть IDE создать редактор', 'id version head_commit files workspace_ref applied_revision applied_source_hash base_revision branch_id created_at empty_program graph_name project_files project_id project_manifest project_primary updated_at user_id', permission='edit', custom=True,
        revision=str, graph_name=(str, ''), prepared_object=(str | None, None))
    add('write.tutorial', 'workspace', editor.tutorial, 'Копировать урок либо целый учебный проект',
        'copy tutorial example вставить урок', 'code_commit origin project_files project_primary request_id status execution_status project_manifest version', permission='edit', custom=True,
        version=int, identifier=str, snapshot=str, path=(str | None, None))
    add('read.selection', 'workspace', editor.selection, 'Переданные строки, хеш и актуальность',
        'shared selection IDE выделение', 'selection current', custom=True,
        selection_id=str)
    add('read.file', 'file', editor.file, 'Страница файла, версия и коммит',
        'read file python code текст файла', 'content sha256 version code_commit next_offset offset path ref total_chars truncated', page=16384, custom=True, paging='text',
        path=str, revision=(str | None, None))
    add('write.files', 'workspace', w.save, 'Сохранить набор файлов атомарно',
        'save files code python изменить файлы', 'code_commit project_files project_primary request_id status project_manifest synchronized_files version', permission='edit',
        version=int, changes=dict[str, str | None], message=(str | None, None))
    add('write.workflow_apply', 'workspace', w.apply, 'Применить программу из IDE',
        'apply workflow graph program publish применить программу схему', 'branch_id draft_id revision status workspace_version project_id', permission='edit',
        version=int, base_revision=str, graph_name=str, bindings=(dict[str, str] | None, None))
    add('write.script', 'workspace', w.apply_script, 'Зафиксировать файлы анализа и контракт выхода без запуска',
        'declare apply script зафиксировать скрипт', 'branch_id code_files definition_name draft_id revision script_request project_id status workspace_version', permission='edit',
        version=int, base_revision=str, name=str, configuration=dict)
    add('submit.script', 'workspace', w.submit_script, 'Отправить зафиксированный скрипт',
        'queue submit script запустить скрипт', 'job_id revision status reused', permission='run',
        version=int, script_request=str, budget=(dict | None, None), environment=(dict | None, None))
    add('search.objects', 'branch', project.objects, 'Доступные объекты ревизии',
        'list objects graph configuration объекты', 'revision objects access active_workflow branch_id head_revision is_branch_owner offset project_id protected total', page=50, custom=True, paging='rows',
        revision=(str | None, None))
    add('read.snapshot', 'project', project.snapshot, 'Опубликованный снимок с действующими правами на поля',
        'published snapshot публикация', 'content revision sha256 next_offset offset total_chars truncated', page=16384, custom=True, paging='text',
        revision=str)
    add('read.object', 'branch', project.entity, 'Объект выбранной версии',
        'read object entity configuration объект', 'content object_name revision sha256 next_offset offset total_chars truncated', page=16384, custom=True, paging='text',
        revision=str, object_name=str)
    add('read.source', 'branch', project.source, 'Файл принятой программы по пути внутри снимка',
        'workflow source code node исходник', 'bundle_hash content files format_id node_id object_name next_offset offset path region revision scope sha256 source_range total_chars truncated', page=16384, custom=True, paging='text',
        revision=str, object_name=str, path=(str | None, None), node_id=(str | None, None))
    add('write.branch', 'project', p.fork, 'Создать ветвь',
        'fork branch ветка', 'branch_id revision project_id', permission='fork',
        revision=str, branch_id=str)
    add('write.project_copy', 'project', p.copy_project, 'Создать независимую копию проекта',
        'copy fork project копия проекта', 'branch_id revision source_project source_revision project_id', permission='fork.project',
        revision=str, title=str)
    add('write.proposal', 'project', p.propose, 'Передать принятую ревизию владельцу',
        'propose changes review предложить', 'author base_revision decided_at decision_note id result_revision created_at project_id reviewer source_branch source_revision status target_revision title', permission='edit',
        branch=str, revision=str, title=str)
    add('search.reviews', 'project', p.list_reviews, 'Список предложений',
        'list proposals review предложения', 'reviews next_offset', page=25, paging='rows')
    add('write.configuration', 'branch', project.configure, 'Применить декларацию через MSB, сохранить отклонённый черновик',
        'configure entity graph save конфигурация', 'branch_id draft_id revision status project_id', permission='edit', custom=True,
        base_revision=str, entity=dict, source_text=(str | None, None), source_origin=(str | None, None), bindings=(dict[str, str] | None, None), json_origin=(str | None, None), library_profile=(dict | None, None))
    add('validate.revision', 'branch', project.validate, 'Проверить контракт операции и граф',
        'validate revision operation contract проверка', 'operation resource_reservation revision scientific_validation status', custom=True,
        revision=str, operation=str, object_name=str, attributes=dict)
    add('submit.operation', 'branch', p.submit, 'Запустить операцию с заданным окружением',
        'submit run operation queue запуск операции', 'job_id revision reused', permission='run',
        revision=str, operation=str, object_name=str, attributes=dict, environment=(dict | None, None))
    add('monitor.job', 'job', jobs.monitor, 'Статус, результат или окно календаря',
        'monitor job status result calendar результат статус', 'status version progress run_ref actions benchmark_steps branch_id checked_hash clock_ticks_s clock_ticks_utc compute_budget content density diagnostics drive_intervals entry_state_count entry_states epoch_utc error global_repair horizon_s id job_id local_window matched next_offset offset outputs phase program_source quantum_s recalculate repair_receipt requested resource_allocation resource_labels resource_wait result_name result_ref revision scheduler_id sha256 solver_origin source time_axis time_scale total_chars truncated violation_count violations', page=16384, custom=True, paging='job',
        result=(bool, False), calendar=(Literal['outputs', 'window'] | None, None), step=(str | None, None), variant=(str | None, None), start_s=(float | None, None), end_s=(float | None, None))
    add('query.value', 'job', jobs.value, 'Прочитать значение результата',
        'read value scalar field result величина значение', 'steps metrics value unit time_scale missing revision publication_sha256 run_ref format_id job_id object_name path step type', custom=True,
        path=(str | None, None), step=(str | None, None))
    add('cancel.job', 'job', jobs.cancel, 'Отменить задание',
        'cancel stop job отменить остановить', 'status version requested accepted branch_id compute_budget error id phase progress resource_allocation resource_wait result_name result_ref reused revision run_ref stopped', permission='run', custom=True)
    add('query.run_diff', 'job', jobs.compare, 'Сравнить ревизии и хеши результатов',
        'compare runs hashes сравнить хеши', 'left right same_result same_revision scientific_comparison', custom=True,
        other_ref=str)
    add('read.workspace', 'workspace', w.read, 'Состояние личной области без создания',
        'workspace files IDE список файлов', 'id version files head_commit active_workflow applied_revision applied_source_hash base_revision branch_id created_at current_project_revision empty_program graph_name project_files project_id project_manifest project_primary selection_id updated_at user_id')
    add('write.replace', 'file', editor.replace, 'Заменить один фрагмент в сохранённом файле',
        'replace text fragment edit code python заменить фрагмент изменить', 'code_commit request_id status version synchronized_files', permission='edit', custom=True,
        version=int, path=str, code_commit=str, before=str, after=str, sha256=str)
    add('read.workspace_history', 'workspace', w.history, 'История личной IDE',
        'workspace git history журнал', 'commits next', page=25, paging='revision',
        revision=(str | None, None))
    add('read.commit', 'workspace', w.git_revision, 'Содержимое коммита IDE',
        'read git commit коммит', 'changes commit files parent',
        commit=str)
    add('read.workspace_draft', 'workspace', w.draft, 'Черновик личной области',
        'draft conflict черновик', 'id payload response status',
        request_id=str)
    add('read.sketch', 'workspace', w.read_sketch, 'Незавершённая схема',
        'read sketch board чертёж', 'bindings graph models positions revision version world world_positions')
    add('write.sketch', 'workspace', w.save_sketch, 'Сохранить незавершённую схему отдельно от программы',
        'save sketch board эскиз', 'code_commit request_id status version', permission='edit',
        version=int, revision=str, world=dict, graph=dict, bindings=dict[str, str], positions=dict, world_positions=dict)
    add('validate.workspace', 'workspace', w.validate, 'Проверить программу IDE без исполнения',
        'validate program workspace syntax python проверить программу', 'status entity bindings source_files base_revision code_commit opaque_ranges projection_hash scope source_hash source_map source_path version',
        version=int, base_revision=str, bindings=(dict[str, str] | None, None))
    add('submit.workspace', 'workspace', w.submit, 'Поставить принятую программу в очередь',
        'submit workspace run program queue рассчитать программу', 'job_id revision status reused', permission='run',
        version=int, bindings=(dict[str, str] | None, None), budget=(dict | None, None), environment=(dict | None, None))
    add('monitor.workspace_jobs', 'workspace', w.runs, 'Задания личной области',
        'workspace jobs очередь IDE', 'jobs')
    add('monitor.workspace_job', 'workspace', w.job, 'Состояние или сохранённый analysis_report',
        'workspace job report отчёт', 'branch_id content error id phase progress compute_budget next_offset offset requested resource_allocation resource_wait result_name result_ref revision sha256 status total_chars truncated version',
        job_id=str, result=(bool, False))
    add('search.script_inputs', 'workspace', w.script_inputs, 'Расчёты и ручные правки с выбором шага и варианта',
        'list script inputs data источники', 'manual_schedules outputs project_input_bytes runs next_offset', page=20, paging='rows',
        job_id=(str | None, None))
    add('read.analysis_inputs', 'workspace', w.local_inputs, 'Подготовить выборку для разрешённого локального анализа',
        'analysis inputs local EDA анализ', 'aliases', permission='edit',
        inputs=(dict | None, None), results=(dict | None, None))
    add('read.script_output', 'workspace', editor.output, 'Постраничный выход скрипта',
        'script output artifact артефакт', 'base64 media_type size_bytes next_offset offset truncated', page=49152, custom=True, paging='bytes',
        job_id=str, name=(str, 'report'))
    add('write.merge_preview', 'workspace', w.merge_preview, 'Создать личное сравнение с принятой программой',
        'preview merge compare конфликт', 'base_graph base_revision code_commit files request_id status target_graph target_revision version', permission='edit',
        version=int, target_revision=str, target_graph=str)
    add('read.merge_file', 'workspace', w.merge_file, 'Файл выбранной стороны слияния',
        'merge file sides стороны', 'base conflict incoming local merged path',
        merge_id=str, path=str)
    add('write.merge_apply', 'workspace', w.merge_apply, 'Применить разрешённые конфликты',
        'apply merge resolve разрешить', 'code_commit graph_name request_id requires_apply status target_revision validation_code version', permission='edit',
        version=int, merge_id=str, resolutions=dict[str, str | None])
    add('read.parameters', 'workspace', w.parameter_state, 'Объявленные параметры и идентификаторы',
        'read parameters параметры', 'bindings code_commit parameters snapshot_parameters version',
        base_revision=str, object_name=str, collection_id=(str | None, None), row_id=(str | None, None))
    add('write.parameters', 'workspace', w.patch_parameters, 'Изменить параметры без запуска',
        'patch edit parameters изменить параметры', 'code_commit parameters request_id requires_preparation status version', permission='edit',
        version=int, base_revision=str, object_name=str, values=dict, auto_names=(bool, False))
    add('read.generator', 'workspace', editor.generator, 'Настройки генератора',
        'generator execution settings генератор', 'base_revision capabilities code_commit configuration data_files execution_editable execution full_edit generator_id output_name protected source_job version', custom=True,
        base_revision=str, object_name=str)
    add('write.generator', 'workspace', w.patch_generator, 'Изменить настройки без выполнения',
        'edit generator settings настройки генератора', 'code_commit request_id requires_preparation status version execution', permission='edit',
        version=int, base_revision=str, object_name=str, execution=dict)
    add('write.preparation_preview', 'workspace', w.preparation_preview, 'Зафиксировать сравнение готового задания подготовки',
        'preparation preview подготовка', 'base_revision entities producer request_id status validated version', permission='edit',
        version=int, base_revision=str, job_id=str, output_name=str)
    add('read.preparation', 'workspace', w.preparation_document, 'Прочитать сравнение подготовки',
        'read preparation comparison сравнение', 'base_revision code_commit entities files producer version',
        preview_id=str)
    add('write.preparation_apply', 'workspace', w.preparation_apply, 'Применить проверенную подготовку в проект',
        'apply preparation применить подготовку', 'objects producer request_id revision status workspace_version', permission='edit',
        version=int, preview_id=str)
    add('search.inputs', 'project', project.inputs, 'Входы и контрольные суммы',
        'list data inputs данные', 'inputs can_upload next_after', page=25, custom=True, paging='after',
        after=(str, ''))
    add('read.input', 'project', project.download, 'Постраничные входные данные',
        'download input file скачать данные', 'base64 filename sha256 size_bytes next_offset offset truncated', page=49152, custom=True, paging='bytes',
        sha256=str)
    add('write.input', 'project', project.upload, 'Загрузить или заменить малый вход по контрольной сумме',
        'upload input file загрузить данные', 'filename reference', permission='edit', custom=True,
        filename=str, content=str, encoding=(Literal['utf8', 'base64'], 'utf8'), media_type=(str, 'application/octet-stream'), replace_sha256=(str | None, None))
    add('search.examples', 'project', project.examples, 'Примеры библиотеки',
        'list examples templates шаблоны', 'examples', custom=True,
        components=(bool, False))
    add('read.library', 'project', project.profiles, 'Компоненты примера и коллекция analysis',
        'authoring library profiles компоненты', 'profiles', custom=True,
        collection=str)
    add('read.run_options', 'project', state.run_options, 'Доступные режимы запуска',
        'run options quota environments среды', 'budget capacity_reserved current environments execution')
    add('read.catalogue', 'project', project.entry, 'Страница каталога',
        'read catalogue section types schemas типы', 'content next_offset offset operations sha256 total_chars truncated types', custom=True,
        section=Literal['operations', 'types', 'input_forms', 'form_schemas', 'configuration_types', 'system_inputs'], name=(str | None, None), environment_id=(str | None, None))
    add('validate.ports', 'project', state.check_connection, 'Проверить совместимость портов до соединения',
        'check ports connection проверить связь', 'diagnostics catalog_digest scientific_validation scope status unreported_context',
        target_operation=str, source_operation=(str | None, None), source_entity=(dict | None, None), environment=(dict | None, None))
    add('read.input_schema', 'branch', project.description, 'Описание требуемого входа',
        'input schema form fields форма', 'adapter clock object_name objects revision scientific_validation scope truncated', custom=True,
        revision=str, object_name=str, parameters=(bool, False), adapter=(str | None, None))
    add('read.bindings', 'branch', project.bindings, 'Привязки программы',
        'workflow bindings links привязки', 'bindings object_name pinned_inputs revision', custom=True,
        revision=str, object_name=str, preparation=(bool, False))
    add('validate.world_preview', 'branch', p.preview_world, 'Предпросмотр мира и world.py',
        'preview world мир', 'physical_inputs source_text',
        revision=str, entity=dict, source_text=(str | None, None), previous_source=(str | None, None), file_selection=(dict | None, None))
    add('validate.workflow_preview', 'branch', p.preview_graph, 'Предпросмотр Python из графа с исходной версией',
        'preview workflow graph граф', 'source_map source_path source_text',
        revision=str, entity=dict, bindings=dict, source_origin=(str | None, None))
    add('write.source', 'branch', project.save_source, 'Сохранить файл конструктора с привязками',
        'save workflow source code сохранить исходник', 'branch_id draft_id revision status project_id', permission='edit', custom=True,
        base_revision=str, object_name=str, source_text=str, bindings=dict)
    add('read.events', 'project', p.events, 'События проекта',
        'events project события', 'cursor events head_cursor', page=50, paging='after',
        after=(int, 0))
    add('read.project_draft', 'project', p.read_draft, 'Конфликтная или отклонённая конфигурация',
        'project draft conflict проект черновик', 'base_revision branch_id error_code id payload request_hash project_id request_key response status user_id',
        draft_id=str)
    add('query.review_diff', 'project', p.review_preview, 'Изменения предложения без принятия',
        'review changes proposal diff различия', 'additions changed conflicts review target',
        identity=str)
    add('monitor.jobs', 'branch', partial(context.list_runs, p), 'Задания ветви или всех разрешённых ветвей',
        'monitor jobs queue runs список очередь', 'runs next_offset offset', page=20, paging='rows',
        revision=(str | None, None), all_branches=(bool, False))
    add('query.training', 'branch', partial(context.training_results, p), 'Веса и наборы данных шага обучения',
        'training results weights datasets обучение', 'results next_offset', page=10, paging='rows',
        revision=str, graph=str, step=str)
    add('monitor.run_context', 'job', partial(context.run_context, p), 'Контекст расчёта',
        'run context manifest manifest inputs входы запуска', 'content engine_usage job manifest sha256 next_offset offset total_chars truncated')
    add('monitor.log', 'job', p.read_log, 'Страница журнала',
        'worker log output логи журнал', 'at_end available data_base64 size_bytes terminal next_offset offset', page=45000, paging='bytes')
    add('monitor.receipt', 'project', ledger.receipt, 'Квитанция отправки или управления по ключу',
        'run receipt request key квитанция', 'branch_id error id job_id phase progress compute_budget requested resource_allocation resource_wait result_name result_ref revision run_ref status version', custom=True,
        key=str, job_id=(str | None, None))
    add('write.run_state', 'job', p.control_job, 'Пауза и продолжение задания',
        'pause resume job приостановить расчёт пауза продолжить', 'status version requested branch_id compute_budget error id phase progress resource_allocation resource_wait result_name result_ref reused revision run_ref', permission='run',
        action=Literal['pause', 'resume'], expected_version=int)
    add('query.schedule_view', 'job', jobs.schedule_view, 'Данные выбранного представления расписания',
        'schedule solver map orbit series baselines benchmark карта орбита временные ряды', 'source baseline_datasets benchmark_steps display_datum epoch_utc external_sources fields input_goals next_offset origin rules search series source_frame spatial stations time_s tracks transform violations visit_count visits zones', page=20, custom=True, paging='rows',
        view=Literal['solver', 'series', 'map', 'orbit', 'baselines', 'benchmark'], step=(str | None, None), variant=(str | None, None), section=(Literal['rules', 'network', 'both'], 'both'), constraint_goal=(str | None, None), constraint_action=(str | None, None), field=(str | None, None), start_s=(float | None, None), end_s=(float | None, None), group_offset=(int, 0), group_limit=(int, 8), line_context=(bool, False), time_s=(float | None, None), resource_id=(str | None, None), dataset=(str | None, None), station_a=(str | None, None), station_b=(str | None, None))
    add('query.slots', 'job', partial(calendar.slots, p), 'Варианты вставки и занятые идентификаторы',
        'schedule slots insertion вставка', 'slots used_ids',
        branch=str, step=(str | None, None), variant=(str | None, None))
    add('query.schedule_preview', 'job', partial(calendar.preview, p), 'Сравнить размещения без сохранения',
        'preview shift placement сдвиг', 'movable original quantum_s starts windows',
        branch=str, action_id=str, changes=list[dict], step=(str | None, None), variant=(str | None, None))
    add('query.schedule_export', 'job', partial(calendar.download, p), 'Полный JSON с учётом черновых изменений',
        'download export schedule выгрузить расписание', 'content source',
        branch=str, step=(str | None, None), variant=(str | None, None), changes=(list[dict] | None, None), movable=(list[str] | None, None))
    add('write.schedule', 'job', jobs.schedule, 'Новый черновик расписания с происхождением',
        'save schedule draft сохранить расписание', 'branch_id changes draft_id kind movable revision project_id status', permission='edit', custom=True,
        branch=str, base_revision=str, name=str, step=(str | None, None), variant=(str | None, None), changes=(list[dict] | None, None), movable=(list[str] | None, None), content=(str, ''))
    add('search.projects', 'account', project.projects, 'Личные и приглашённые проекты, поиск и страницы',
        'find projects проекты', 'projects next_offset ref scopes', page=30, custom=True, paging='rows',
        group=(Literal['all', 'own', 'invited'], 'all'))
    add('execute.trial', 'workspace', jobs.trial, 'Короткая проба в изоляции', 'trial test isolated script пробный запуск', 'trial status budget job_id reused revision', permission='run', custom=True,
        version=int, script_request=str, budget=(dict | None, None), environment=(dict | None, None))
    add('display.link', 'object', jobs.display, 'Открыть в APS', 'show link gantt показать ссылку график', 'url switched', custom=True,
        view=Literal['document', 'ide', 'graph', 'queue', 'table', 'gantt', 'analysis'], branch_id=(str | None, None),
        revision=(str | None, None), path=(str | None, None), commit=(str | None, None), document_id=(str | None, None),
        step=(str | None, None), variant=(str | None, None), node=(str | None, None), ui_session_id=(str | None, None))
    add('query.metric', 'job', jobs.metric, 'Сравнить физический показатель', 'metric statistics compare units average среднее единицы', 'values unit origin statistics missing',
        custom=True, path=str, step=str, unit=str, other_refs=list[str], group_by=(Literal['revision', 'run'] | None, None))
    return operations
