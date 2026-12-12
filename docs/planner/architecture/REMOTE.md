# Отправить вычисление на сервер

`MissionPlanner` выполняет локальные операции. `RemotePlanner` из `planner.client` отправляет запросы проекту по HTTP. Расчёт выполняет серверная очередь. Для отправки заявки клиенту не нужны `aps_app` и локальные научные провайдеры.

Установите дополнительную зависимость:

```bash
python -m pip install 'asc-mission-planner[remote]'
```

Получите токен одного проекта с правами `read` и `run` по
[инструкции приложения](../../app/deployment/AUTH.md). В проекте уже должны
быть сохранены нужные входы и схема вычислений `PipelineDefinition`. В этом
примере схема рабочей ветви `work` использует вход `input`.

```python
import os
from planner.client import RemotePlanner

with RemotePlanner('https://aps.example.org',
                   project_id=os.environ['APS_PROJECT'],
                   token=os.environ['APS_TOKEN']) as remote:
    source = remote.revision('work')
    job = remote.submit_pipeline('work', source['revision'], source['active_workflow'],
                                 bindings={'input': 'input'})
    print(job.to_dict())  # ID, ревизия, ключ запроса; без токена.
    state = job.wait(timeout=60)
    if state['status'] == 'COMPLETE':
        saved = job.result()
        print(saved['manifest']['project_fingerprint'])
```

URL, токен, project ID и имена входов задаёт пользователь. Этот сетевой
пример требует подготовленного сервера. `COMPLETE` означает завершение
операции: физическую допустимость и научную пригодность нужно читать в её
результате. Клиент сверяет принадлежность ответа заданию и исходной ревизии.

## Запуск и восстановление связи

`remote.upload_file(path, media_type='application/octet-stream')` передаёт
выбранный локальный файл порциями и возвращает проверенный ArtifactRef.
В конфигурации модели используйте `ref.to_dict()`. Указатель закрепляет
байты по SHA-256. `remote.inputs()` перечисляет зарегистрированные входные
файлы проекта; следующая страница читается с `after=next_after`.

`remote.published_revision(revision)` читает опубликованный снимок проекта в пределах текущих прав. После снятия публикации метод возвращает `0945_PROJECT_NOT_FOUND`.

`remote.branches()` перечисляет ветви проекта. `remote.history(revision)`
возвращает авторов и время принятых ревизий по цепочке родителей. Для следующей
страницы передайте `next_revision`. `remote.compare_revisions(before, after)`
читает изменённые пути и значения в пределах ваших прав. При большом числе
изменений продолжайте с `offset=next_offset`.

`remote.revision(branch)` возвращает имя текущей схемы в `active_workflow`.
Сохраняйте исправления под этим именем в новой ревизии ветви. Для сравнения
прочтите прежний исходник с явным `revision`.

`remote.fork(revision, branch_id)` создаёт рабочую ветвь. Для независимого
проекта используйте `remote.copy_project(revision, title, request_key=key)`
с отдельным правом `fork.project`. Квитанция содержит новый project_id,
ревизию и исходную ревизию. Для следующих действий в копии нужен её собственный
токен.

`remote.propose(branch, revision, title)` передаёт закреплённую версию
владельцу на рассмотрение. `remote.reviews()` показывает свои предложения
или все предложения владельцу, `remote.review(identity)` открывает сравнение.
Решение о protected main владелец принимает в приложении.

`submit_pipeline` вызывает зарегистрированную операцию `run_pipeline`.
Для другой операции используйте `submit(branch_id, revision, operation,
object_name, attributes=...)`, например для графа обучения —
`run_training_pipeline`. Типы, providers и бюджет проверяет общий серверный
контракт. Произвольный скрипт можно передать через рабочую область и поставить
отдельным заданием с закреплёнными файлами, бюджетом и окружением.

Заявка закрепляет выбранную ревизию. Последующие правки ветви не меняют
этот расчёт. Каждый новый submit по умолчанию получает отдельный ключ и
создаёт отдельное задание. Для сетевого повтора передайте тот же
`request_key`: тело запроса фиксируется до отправки, один потерянный ответ
повторяется с прежним ключом.

`environments()` и `catalogue(environment_id)` читают утверждённые сервером
среды. В submit/submit_pipeline можно передать
`environment={'id': 'cpu', 'revision': 1}`. Выбор закрепляется в запросе;
несовпадение runtime вызывает отказ. Порядок утверждения и текущие границы
запуска образов описаны в [приложении](../../app/architecture/JOBS.md).

Если связь не восстановилась, `RemoteError.details['request_key']` содержит
ключ для `remote.recover_submission(key)`. Этот вызов только ищет принятую
заявку и возвращает `JobHandle`. `1337_SUBMISSION_NOT_FOUND` означает, что
подтверждения пока нет. Он не доказывает отсутствие ещё обрабатываемого
запроса. Повтор отправки должен сохранять ключ и исходное тело.

## Расписание опубликованного результата

`job = remote.job(job_id)` выбирает ревизию запуска. Получите шаги L2 и точки фронта L1 через `job.calendar_outputs()`. Прочтите действия через `job.calendar(step=step, variant=variant, start_s=a, end_s=b)`. Границы страницы задаются в секундах от эпохи. Для прямого задания L2 значения step и variant необязательны. Передайте изменения в `remote.revise_calendar(branch, base_revision, job_id, name, changes, step=step)`. Для L1 добавьте variant. Запустите check или repair через `remote.submit`. Пересобранная программа с `kind="program"` принимает `run_task/evaluate_experiment_system`.

## JobHandle

| Действие | Результат |
| --- | --- |
| `status()` | Состояние, фаза, версия, progress и ссылка на результат |
| `wait(timeout, poll_interval=...)` | Ожидание завершения либо PAUSED/UNKNOWN_EXTERNAL_OUTCOME |
| `pause()`, `resume()`, `cancel()` | Версионированная команда общей очереди |
| `command_receipt(request_key)` | Прежнее подтверждение команды после потери связи |
| `logs(offset=..., limit=...)` | Страница точных байтов worker.log, максимум 64 KiB |
| `result_ref` | Адрес результата и manifest в проекте; до COMPLETE — None |
| `result()` | Сохранённые MSB-результат и RunManifest |
| `read_value(path, step=...)` | Значение поля сохранённого результата по JSON Pointer, идентификаторы задания и ревизии, отпечаток объекта |
| `to_dict()` | Переносимые project/job/revision/request IDs без credentials |

Таймаут `wait` прекращает только ожидание клиента. Задание продолжает работу.
Закрытие клиента также не отменяет его. При отказе или остановке wait
возвращает фактическое состояние. Он не подставляет успешный результат.

Управление требует `run`, чтения всех входов и авторства задания либо роли
владельца проекта. Можно явно передать `expected_version` и `request_key`.
Устаревшая версия даёт `0556_JOB_VERSION_CONFLICT`; её нельзя автоматически
заменять новой ради повторения команды. Повтор принятой команды возвращает
её прежнее подтверждение, даже если задание уже перешло дальше. Текущее
состояние читается отдельно через status.

`JobResultRef` — адрес MSB-объекта и manifest на сервере. Он не подменяет
`ArtifactRef`, который описывает байты CAS. `LogChunk.data` содержит байты;
`next_offset` позволяет продолжить чтение. Для UTF-8 на границе страниц
используйте потоковый декодер. `text` предназначен для краткого просмотра.

`events(after=..., limit=...)` читает страницу серверных событий с cursor.
Браузер может использовать [SSE сервера](../../app/architecture/PROJECTS.md).
Progress читается через status; события состояния не передают большие массивы.

## Файлы, граф и IDE одного проекта

`remote.workflow('work', 'graph', revision=revision)` возвращает принятую
декларацию, её текст, карту шагов и хеш. Для проекта v2 ответ также содержит
manifest и файлы. Чтобы опубликовать производный граф с сохранением комментариев
и свободного Python, передайте прежнее имя в
`remote.configure('work', revision, entity, source_origin='graph', request_key=key)`.

Под проектным токеном автора Python открывает ту же личную рабочую область, что
и IDE. Для изменения файлов и применения графа нужно право edit. Например,
если автор уже отредактировал локальную копию `main.py`:

```python
from pathlib import Path

ws = remote.open_workspace('work', revision, graph_name='graph')
base = ws.state()
saved = ws.save_files(base['version'], {'main.py': Path('main.py').read_text()})
ws.validate(saved['version'], revision)
receipt = ws.apply_workflow(saved['version'], revision, 'graph')
job = ws.submit_pipeline(receipt['workspace_version'], bindings={'system': 'world'})
```

`read_file(path)` читает частную версию. При конфликте версий `draft(request_id)`
возвращает автору отклонённый текст. Для слияния с принятой ревизией используйте
`preview_merge`, `merge_file` и `apply_merge`. После разрешения конфликта автор
отдельно публикует граф. Повтор запроса после потери ответа использует сохранённые
версию, тело и `request_key`.

`apply_script(version, base_revision, name, configuration)` сохраняет явный
контракт RunScript. В нём перечисляются файлы, entrypoint, аргументы, входы
и ожидаемые выходы. В `submit_script` передайте полученные `workspace_version`
и `script_request`, закреплённые `environment={'id': ..., 'revision': ...}`
и `compute_budget`. Задания возвращают обычный JobHandle. Для результата
подготовки конфигураций `preview_preparation` показывает изменения,
`accept_preparation` публикует их, `generator` читает происхождение.

## Окружение клиента

По умолчанию нужен HTTPS с проверкой сертификата. Свой доверенный CA можно
передать через `ssl_context`. `allow_insecure=True` явно разрешает локальный
HTTP. Перенаправления не исполняются автоматически, credentials не помещаются
в URL. Транспорт использует только JSON, без pickle или переноса живых функций.

Внутри bounded job этот SDK запрещает submit/resume/wait по служебному
признаку окружения. Там используется локальный `MissionPlanner`; вложенная
блокирующая очередь без контракта наследования бюджета не поддерживается.
Этот отказ защищает от случайного deadlock и не заменяет контейнерную изоляцию.

[Локальный Python API](API.md), [Хранение](STORAGE.md), [Установка](../deployment/LIBRARY.md).
