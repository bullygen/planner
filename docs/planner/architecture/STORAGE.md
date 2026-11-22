# Сохранить входы, результаты и файлы

В блокноте `MissionPlanner` работает с проектом в памяти. `ProjectStore`
сохраняет его на диске и переносит артефакты. Для исследования используйте
свой постоянный каталог, например `data/notebook`; временный каталог ниже
нужен только для независимой проверки примера.

<!-- example: runnable explicit_project_storage -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from planner.domain import ObservationGoal, TimeWindow
from planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    root = Path(directory)
    store = ProjectStore(root / 'data')
    project = store.create('my-observations', title='Мои наблюдения')
    version = project.fingerprint()
    goal = ObservationGoal(name='exposure', kind='point', target_id='my-source',
        duration_s=10., resources=['my-instrument'],
        windows=[TimeWindow(name='allowed', start_s=0., end_s=30.)])
    project.add_item(goal)
    # Сохраняется намерение, ещё без физической модели и проверки исполнения.
    store.save(project.name, project, expected_fingerprint=version)
    restored = store.open(project.name)
    assert restored.get_item('exposure').duration_s == 10.

    # Научный файл хранится как неизменяемые байты; единицы указаны в заголовке.
    values = b'time_s,flux_jy\n0,1.2\n1,1.3\n'
    reference = store.put_artifact(project.name, values, role='measurements', media_type='text/csv')
    assert store.read_artifact(project.name, reference) == values
    store.upload(project.name, 'observations.csv', values)
    bundle = store.export_bundle(project.name, root / 'observations.tar.gz')
    imported = store.import_bundle('copy', bundle)
    assert imported.get_item('exposure').to_dict() == goal.to_dict()
```

Перед вычислением подключите хранилище к `MissionPlanner(project,
artifact_store=store, run_directory=...)`. После нужных шагов вызовите
`store.save(project.name, project)`. Для совместной работы используйте
`store.lock(project.name)` или короткий `store.mutate(...)`; проект нужно
создать до получения его блокировки. `create` не перезаписывает существующий
проект. `expected_fingerprint` обнаруживает параллельное изменение.

## Изменить постановку, сохранив прежний результат

Операции публикуют неизменяемые версии. Клонируйте вход, измените его параметры
и сохраните через `planner.configure`. Правка уже опубликованного результата
вызывает `PUBLISHED_RESULT_CHANGED`; его имя и индекс публикаций нельзя
использовать для подмены данных. Replay выполняется на отдельном исходном
проекте, сохраняя результаты предыдущего опыта.

## Повторить сохранённое задание

`replay_run(store, source_id, run_id, target_id)` проверяет журнал, версию вычислителя и исходный снимок, затем выполняет MSB replay в новом проекте. Для задания отдельного worker достаточно его объявленных CAS-входов. Таблицы SOAP берутся из закреплённой заявки. История остальных заданий остаётся в исходном проекте.

Если JobEnvelope закрепил один запрос MSB, replay выполняет этот запрос один раз и сверяет фактическую последовательность операций, параметры, статусы и связи между объектами. Число сверенных вызовов возвращается в `verified_nested_dispatches`. Поле `same_output` показывает точное равенство итоговых снимков. Новый запуск SOAP имеет собственный ID; значения телеметрии, измерений и оценок можно сравнить отдельно. Для внешнего воздействия требуется отдельное решение оператора.

## Прочитать крупный результат

Телеметрия и массивы могут лежать отдельно в CAS. `ArtifactRef` содержит путь,
размер и SHA256; `store.read_artifact` проверяет целостность. Для объекта с
`payload_refs` вызовите `planner.materialize(result)` перед чтением массивов.
Большой файл публикуется через `store.put_artifact_file(project_id, path, ...)`
частями, без чтения целиком в память.

`store.verify(project_id)` проверяет хранимые артефакты. Экспорт проекта
переносит файлы проекта, но не устанавливает библиотеки и не копирует
произвольные абсолютные пути из конфигурации. Эфемериды, каталоги и окружение
моделей нужно подготовить явно. [Внешние зависимости](../external_modules/README.md).

## Перейти на пакет planner

Короткие имена MSB-типов и формат `ProjectStore` сохранены. Обычное открытие
прежнего проекта не выполняет модели и не переписывает данные. Для проверяемой
копии используйте версионированный мигратор установленной библиотеки:

```bash
python -m planner.storage.package_migration --data-root data --source baseline --target baseline-planner
python -m planner.storage.package_migration --data-root data --source baseline --target baseline-planner --apply
```

Первый вызов проверяет проект и CAS и выдаёт dry-run. Второй создаёт отдельный
проект только после проверки копии. Оригинальный JSON сохраняется в CAS копии,
паспорт — в `files/migrations/package-1.0.json`. Числа, единицы, физические
payload, опубликованные результаты, журналы и прежние конверты не переписываются.
Существующий целевой проект вызывает отказ. Пользовательский Python-код и
активные записи серверной очереди этот мигратор не изменяет.

`resolve_type_alias` разрешает прежние полные имена **зарегистрированных типов
ядра** через allowlist без импорта по строке. Эта карта не интерпретирует поля
`type` внутри произвольных физических данных. Новые внешние типы требуют
своего установленного совместимого провайдера. Изменение реализации не даёт
права продолжить старый численный job с другим кодом: для него нужен прежний
runtime либо новая явная подача.

## Продолжить прерванный расчёт

Очередь сохраняет `JobEnvelope` в `runs/<job_id>/request.json`: нормализованную
операцию, контракт, бюджет, состав кода и фабрик, исходный проект и его файлы
через `ArtifactRef`. Worker заново проверяет эти идентичности. Изменившиеся
входы или код требуют новой подачи, а не продолжения старого расчёта.
Старые запросы без конверта читаются в прежнем формате.

При повторе одной заявки опубликованный `RunManifest` подтверждает завершение
даже после сбоя между записью проекта и обновлением очереди. Проверяются
результаты и файлы; вычисление повторно не запускается. Ключ идемпотентности
определяется контрактом, входами, кодом и параметрами. Отдельные вызовы
`enqueue` остаются отдельными заявками, а не общим кэшем результатов.
Если предыдущая попытка могла выполнить внешнюю команду, повтор блокируется
с `JOB_RETRY_UNSAFE`: сначала выясните состояние прибора или внешнего сервиса.

Код находится в `src` и `external`, пользовательские программы — в `tutorials`. Локальное приложение хранит базу и каталоги проектов в `build/aps`. [Перенос хранилища](../../app/deployment/STORAGE.md).
