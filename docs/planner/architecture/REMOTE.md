# Отправить вычисление на сервер

`MissionPlanner` выполняет операции локально. `RemotePlanner` из `planner.client` ставит задания в очередь сервера по HTTP. Клиенту не нужны `aps_app` и научные модули. Установите зависимость для удалённых вызовов.

```bash
python -m pip install 'asc-mission-planner[remote]'
```

[Получите токен проекта](../../app/deployment/AUTH.md) с правами `read` и `run`. Сохраните входы и схему вычислений `PipelineDefinition` в проекте. Замените адрес сервера и задайте `APS_PROJECT` и `APS_TOKEN`. В примере ветвь `work` использует вход `input`.

<!-- example: remote submit -->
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

`COMPLETE` подтверждает завершение операции. Физическую допустимость и научную пригодность проверьте по результату. Клиент сверяет задание и исходную ревизию.

## Запуск и восстановление связи

| Вызов | Результат |
| --- | --- |
| `remote.upload_file(path, media_type='application/octet-stream')` | Передаёт файл порциями. Возвращает проверенный `ArtifactRef` с SHA-256. В конфигурации модели используйте `ref.to_dict()` |
| `remote.inputs()` | Файлы проекта. Продолжение по `after=next_after` |
| `remote.published_revision(revision)` | Доступный пользователю опубликованный снимок. После снятия публикации вернётся `0945_PROJECT_NOT_FOUND` |
| `remote.branches()` | Ветви проекта |
| `remote.history(revision)` | Авторы и время принятых ревизий по цепочке родителей. Продолжение по `next_revision` |
| `remote.compare_revisions(before, after)` | Доступные пользователю изменения путей и значений. Продолжение по `offset=next_offset` |
| `remote.revision(branch)` | Имя схемы в `active_workflow`. Сохраняйте его при правках. Для чтения прежнего кода укажите `revision` |
| `remote.fork(revision, branch_id)` | Новая рабочая ветвь |
| `remote.copy_project(revision, title, request_key=key)` | Независимая копия. Нужны право `fork.project` и отдельный токен для работы с копией. Квитанция содержит новый `project_id`, новую и исходную ревизии |
| `remote.propose(branch, revision, title)` | Предложение владельцу принять закреплённую ревизию в защищённую ветвь main. Владелец решает в приложении |
| `remote.reviews()`, `remote.review(identity)` | Список своих предложений и сравнение для выбранного. Владелец видит все предложения |

`submit_pipeline` вызывает `run_pipeline`. Другие операции, включая `run_training_pipeline`, ставьте в очередь через `submit(branch_id, revision, operation, object_name, attributes=...)`. Сервер проверяет типы, поставщиков и бюджет. Правки ветви после отправки не меняют задание.

Выберите утверждённую среду через `environments()` и `catalogue(environment_id)`. В обоих вызовах отправки можно задать `environment={'id': 'cpu', 'revision': 1}`. При несовпадении среды сервер отклоняет запуск. [Утверждение и ограничения образов](../../app/architecture/JOBS.md).

Каждая новая заявка по умолчанию получает свой ключ. Если ответ потерян, клиент один раз повторит запрос с прежними телом и `request_key`. При повторном сбое вызовите `remote.recover_submission(key)` с ключом из `RemoteError.details['request_key']`. Метод ищет принятую заявку и возвращает `JobHandle`. Код `1337_SUBMISSION_NOT_FOUND` возможен, пока сервер обрабатывает запрос. При повторной отправке сохраните исходные ключ и тело.

## Расписание опубликованного результата

Откройте ревизию запуска через `job = remote.job(job_id)`. Выберите шаг L2 и вариант L1 из `job.calendar_outputs()`. Вызовите `job.calendar(step=step, variant=variant, start_s=a, end_s=b)`. Границы страницы задайте в секундах от эпохи. Для прямого задания L2 `step` и `variant` необязательны.

Передайте правки в `remote.revise_calendar(branch, base_revision, job_id, name, changes, step=step)`. Для L1 добавьте `variant`. Через `remote.submit` запустите `check` или `repair`. Для программы с `kind="program"` используйте `run_task/evaluate_experiment_system`.

## JobHandle

| Действие | Результат |
| --- | --- |
| `status(timeout=...)` | Состояние, фаза, версия, ход работы и ссылка на результат. Необязательный таймаут в секундах ограничивает ожидание одного ответа |
| `wait(timeout, poll_interval=...)` | Ожидание завершения либо PAUSED/UNKNOWN_EXTERNAL_OUTCOME |
| `control('pause')`, `control('resume')`, `control('cancel')` | Команда общей очереди с проверкой версии |
| `command_receipt(request_key)` | Прежнее подтверждение команды после потери связи |
| `logs(offset=..., limit=...)` | Страница точных байтов worker.log, максимум 64 KiB |
| `result_ref` | Адрес результата и описания запуска в проекте. До `COMPLETE` возвращает `None` |
| `result()` | Сохранённые MSB-результат и RunManifest |
| `read_value(path, step=...)` | Значение поля сохранённого результата по JSON Pointer, идентификаторы задания и ревизии, отпечаток объекта |
| `to_dict()` | Имена проекта, задания, ревизии и запроса без данных доступа |

При отказе или остановке `wait` возвращает фактическое состояние. Таймаут и закрытие клиента не отменяют задание.

Для управления нужны право `run`, чтение всех входов и авторство задания либо роль владельца проекта. Можно указать `expected_version` и `request_key`. При `0556_JOB_VERSION_CONFLICT` прочтите `status()` и проверьте состояние до новой команды. Не заменяйте версию автоматически. Повтор принятой команды вернёт прежнее подтверждение.

`JobResultRef` указывает на объект MSB и описание запуска на сервере. `ArtifactRef` описывает байты в хранилище CAS. Читайте `LogChunk.data` по страницам с `next_offset`. Символ UTF-8 может оказаться на границе страниц. Передавайте очередной фрагмент в `codecs.getincrementaldecoder('utf-8')()` через метод `decode(chunk.data, final=chunk.at_end and chunk.terminal)`. Сохраняйте один декодер до конца чтения.

`events(after=..., limit=...)` возвращает страницу событий с курсором без больших массивов. В браузере доступен [SSE сервера](../../app/architecture/PROJECTS.md). Ход расчёта показывает `status()`.

## Файлы, вычисления и IDE одного проекта

В примере схема называется `graph`. Вызов `remote.workflow('work', 'graph', revision=revision)` возвращает принятую декларацию, текст, карту шагов и хеш. Для проекта v2 он также возвращает описание проекта и файлы. Сохраните имя схемы в `remote.configure('work', revision, entity, source_origin='graph', request_key=key)`, чтобы оставить комментарии и свободный код Python.

По токену автора Python и IDE открывают одну личную область. Для правки файлов и применения вычислений нужно право `edit`. Пример переносит локальные изменения `main.py`.

<!-- example: remote workspace -->
```python
from pathlib import Path

ws = remote.open_workspace('work', revision, graph_name='graph')
base = ws.state()
saved = ws.save_files(base['version'], {'main.py': Path('main.py').read_text()})
ws.validate(saved['version'], revision)
receipt = ws.apply_workflow(saved['version'], revision, 'graph')
job = ws.submit_pipeline(receipt['workspace_version'], bindings={'system': 'world'})
```

`read_file(path)` читает личную версию. При конфликте `draft(request_id)` возвращает автору отклонённый текст. Для слияния с принятой ревизией вызовите `preview_merge`, `merge_file` и `apply_merge`. Затем отдельно примените вычисления. При потере ответа сохраните версию, тело и `request_key`.

`apply_script(version, base_revision, name, configuration)` сохраняет условия запуска RunScript — файлы, точку входа, аргументы, входы и ожидаемые выходы. Передайте в `submit_script` полученные `workspace_version`, `script_request`, выбранное окружение `environment={'id': ..., 'revision': ...}` и `compute_budget`. Метод вернёт `JobHandle`. Для задания подготовки `preview_preparation` показывает изменения, `accept_preparation` публикует их, `generator` читает происхождение.

## Окружение клиента

По умолчанию клиент проверяет сертификат HTTPS. Доверенный центр сертификации задайте через `ssl_context`. Локальный HTTP разрешает `allow_insecure=True`. Клиент не следует перенаправлениям автоматически и не помещает данные доступа в URL. Передавайте только JSON, без pickle и функций.

В задании с ограниченным бюджетом используйте локальный `MissionPlanner`. По признаку окружения SDK запрещает `submit`, `control('resume')` и `wait`. Вложенная очередь без наследования бюджета может заблокировать расчёт. Эта проверка не заменяет изоляцию контейнера.

[Локальный Python API](API.md), [Хранение](STORAGE.md), [Установка](../deployment/LIBRARY.md).
