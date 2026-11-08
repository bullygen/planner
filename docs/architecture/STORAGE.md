# Проект, файлы и сохранение результатов

Расчёт в блокноте и сохранённый эксперимент — разные вещи. Объект Python
может исчезнуть вместе с процессом, а для повторного анализа нужны исходная
задача, результаты и связанные файлы. `ProjectStore` хранит проект на диске;
`MissionPlanner` выполняет операции над загруженным проектом. Открытие файла
проекта само по себе не повторяет физический расчёт.

## Где лежат код и данные

| Путь | Содержание |
| --- | --- |
| `src/mission_planner/` | Код планировщика |
| `external/` | Внешние исходники, Python-библиотеки и установленные вычислительные программы |
| `data/` | Входы, проекты, задания, история и результаты |
| `tutorials/` | Запускаемые примеры Python |
| `build/` | Собранные пакеты и машинные материалы проверок |

Установленный SOAP находится в `external/spacecraft/soap_runtime`.
Его входы и история находятся в `data/system/simulators/soap`.
Каталог кода SOAP и каталог его данных передаются адаптеру раздельно.

CLI и служба выбирают общее хранилище через `--data-root` или
`MISSION_PLANNER_DATA`. При прямом использовании Python путь передаётся
конструктору `ProjectStore`.

## `ProjectStore(data_root, quota_bytes=...)`

`data_root` — путь к хранилищу, строка или `Path`. Внутри создаётся папка
`projects`. `quota_bytes` используется проверками размера публикуемых и
загружаемых файлов, а также импортируемого архива; по умолчанию это 20 GiB.
Эта величина не ограничивает оперативную память вычислительного процесса.

Идентификатор проекта содержит до 80 латинских букв, цифр, дефисов и
подчёркиваний; первым символом должна быть буква или цифра.
Русское название опыта задаётся отдельно аргументом `title`.

## `create(project_id, title=...)`, `open(project_id)` и `project_path(project_id)`

`create` создаёт новый проект и необходимые каталоги. Существующий каталог
не перезаписывается. `open` читает сохранённое представление и восстанавливает
типы объектов MSB; отсутствующий проект даёт `FileNotFoundError`.
Оба метода возвращают `MissionProject`.

`project_path` возвращает путь `data_root/projects/project_id`. Это способ
найти каталог проекта, а не загрузить его содержимое.

<!-- example: runnable create_stored_project -->
```python
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    created = store.create('antenna-study', title='Учебный опыт антенной сети')
    opened = store.open('antenna-study')
    assert created.name == opened.name == 'antenna-study'
    assert store.project_path('antenna-study').is_dir()
```

Временные каталоги в этой главе позволяют выполнять примеры независимо
от ваших данных. Для сохраняемого опыта замените их своим каталогом,
например `data/notebook`.

## `save(project_id, project, expected_fingerprint=None)`

Метод сохраняет загруженный и изменённый объект проекта. Для защиты от
потери параллельного изменения можно передать маркер версии, полученный
**до** изменения объекта. Если файл проекта с тех пор изменился,
возникает `REVISION_CONFLICT`.

Маркер является служебным значением. Не нужно выписывать или сравнивать
его вручную: достаточно сохранить в переменную и передать обратно API.

<!-- example: runnable save_input_project -->
```python
from tempfile import TemporaryDirectory
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    project = store.create('saved-input')
    version = project.fingerprint()
    intent = demo_intent(scan_count=1)
    project.add_item(intent)
    store.save('saved-input', project, expected_fingerprint=version)
    restored = store.open('saved-input').get_item(intent.name)
    assert restored.to_dict() == intent.to_dict()
```

Сохранение публикует целую корректную JSON-версию проекта. Промежуточный
недописанный файл не должен становиться текущим проектом.

## `mutate(project_id, callback, expected_fingerprint=None)`

Метод загружает свежий проект, вызывает `callback(project)` и сохраняет
изменение под блокировкой записи. Возвращается результат функции `callback`.
Если функция завершается исключением, изменённый проект не сохраняется.
Это удобно для короткой операции добавления или настройки входа.

<!-- example: runnable mutate_project -->
```python
from tempfile import TemporaryDirectory
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    store.create('mutation-example')
    intent = demo_intent(scan_count=1)

    def add_input(project):
        project.add_item(intent)
        return intent.name

    name = store.mutate('mutation-example', add_input)
    assert store.open('mutation-example').get_item(name).name == name
```

Длительный расчёт не обязан выполняться внутри такой короткой операции
записи. Общая очередь организует вычисления и публикацию их результатов
отдельно; блокировка файла не является вычислительным бюджетом.

## `list_projects()`

Возвращается список небольших словарей с идентификатором, названием,
признаком архивирования и служебными сведениями о версии. Крупные файлы
измерений при построении списка не загружаются. Если описание отдельного
проекта не удаётся прочитать, он может быть отмечен полем `integrity='error'`.

<!-- example: runnable list_saved_projects -->
```python
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    store.create('one', title='Первый опыт')
    store.create('two', title='Второй опыт')
    assert [row['id'] for row in store.list_projects()] == ['one', 'two']
```

## `put_artifact(...)` и `read_artifact(...)` — неизменяемые данные

```python
put_artifact(project_id, data, *, role='data', media_type='application/json')
read_artifact(project_id, reference)
```

`data` — байты. Первый метод записывает их и возвращает `ArtifactRef`,
содержащий путь, размер, назначение и сведения для проверки целостности.
Одинаковые байты не требуют второй физической копии. Второй метод принимает
эту ссылку и возвращает проверенные байты; несовпадение размера или
содержимого даёт `ARTIFACT_CORRUPTED`.

Сохранение байтов не определяет их физический смысл. Единицы, источник
измерения и форма массива должны быть описаны в связанном объекте данных.

<!-- example: runnable store_measurement_file -->
```python
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    store.create('measurements')
    data = b'time_s,flux_jy\n0,1.2\n1,1.3\n'
    reference = store.put_artifact(
        'measurements', data, role='measurements', media_type='text/csv',
    )
    assert reference.size_bytes == len(data)
    assert store.read_artifact('measurements', reference) == data
```

## `put_artifact_file(project_id, source, ...)` — публикация большого файла

Этот вариант принимает путь к уже созданному файлу. Копирование выполняется
частями, без загрузки файла целиком в оперативную память. Перед публикацией
сверяются скопированные данные и размер; изменение исходника во время
операции даёт `ARTIFACT_CHANGED`.

Метод возвращает такой же `ArtifactRef`, как `put_artifact`.
Исходный файл не становится исполняемым модулем и не переносится в код приложения.

<!-- example: runnable publish_file -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / 'measurements.txt'
    source.write_text('1.0\n2.0\n')
    store = ProjectStore(root / 'data')
    store.create('published-file')
    reference = store.put_artifact_file('published-file', source, media_type='text/plain')
    assert store.read_artifact('published-file', reference) == source.read_bytes()
```

## `upload()`, `trash()` и `restore()` — пользовательские файлы

`upload(project_id, relative, data)` записывает байты по пути внутри
`files/`. При замене существующего файла предыдущая копия сохраняется
в каталоге версий. Возвращаются относительный путь, размер и служебные
сведения о целостности.

`trash(project_id, relative)` переносит файл в корзину проекта и возвращает
маркер восстановления. `restore(project_id, token)` использует этот маркер.
Если по исходному пути уже появился другой файл, восстановление отказывает
с `FILE_EXISTS`, чтобы не затереть новую запись.

<!-- example: runnable user_file_roundtrip -->
```python
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    store.create('user-files')
    store.upload('user-files', 'notes.txt', b'observation notes')
    token = store.trash('user-files', 'notes.txt')
    store.restore('user-files', token)
    path = store.project_path('user-files') / 'files' / 'notes.txt'
    assert path.read_bytes() == b'observation notes'
```

## `export_bundle()`, `import_bundle()` и `clone()`

```python
export_bundle(project_id, destination)
import_bundle(project_id, source)
clone(source_id, target_id)
```

Экспорт создаёт архив проекта с его обычными файлами и описанием целостности.
Временные файлы, корзина, прежние экспорты и символические ссылки в архив
не включаются. Импорт требует нового имени проекта, проверяет содержимое
и возвращает `MissionProject`. `clone` выполняет такое же копирование
между двумя проектами одного хранилища.

Архив проекта не устанавливает внешние библиотеки и не собирает произвольные
пути, записанные строками в конфигурации. Внешние научные данные и вычислительное
окружение следует подготавливать отдельно.

<!-- example: runnable portable_project -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    root = Path(directory)
    store = ProjectStore(root / 'data')
    store.create('original')
    store.upload('original', 'input.txt', b'physical input')
    bundle = store.export_bundle('original', root / 'project.tar.gz')
    restored = store.import_bundle('restored', bundle)
    copied = store.clone('original', 'copy')
    assert restored.name == 'restored'
    assert copied.name == 'copy'
    assert (store.project_path('restored') / 'files/input.txt').read_bytes() == b'physical input'
```

## `verify(project_id)` — проверка хранимых данных

Метод читает проект и проверяет содержимое файлов, присутствующих в
объектном хранилище. Результат содержит `ok`, `artifacts_checked` и
`corrupted`. Для проверки загрузки конкретной ссылки применяется
`read_artifact`; именно она обращается к требуемому файлу и проверяет
его размер и содержание.

<!-- example: runnable verify_stored_data -->
```python
from tempfile import TemporaryDirectory
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    store = ProjectStore(directory)
    store.create('verification')
    store.put_artifact('verification', b'saved data', media_type='text/plain')
    result = store.verify('verification')
    assert result['ok']
    assert result['artifacts_checked'] == 1
```

Проверка целостности не является повторным научным оцениванием. Правильные
байты могут содержать неверную физическую постановку; проверять её нужно
соответствующими расчётными модулями.

## Файлы внешней обучаемой модели

Внешний L5 сохраняет данные через тот же `ProjectStore`. `TrainingRun.artifacts`
содержит файлы состояния с ролями `external-state:имя`, исходную задачу
`external-source` и паспорт `external-contract`. Паспорт связывает
параметры, исходные условия, реализацию библиотеки и сохранённое состояние.
До вызова внешнего загрузчика проверяются паспорт, размер и содержимое файлов.
Загрузчик получает рабочие копии; изменение такой копии не меняет артефакт.

Внутри проекта каталог `external-training` хранит JSON-запись последнего
checkpoint каждой точной учебной задачи. Имена вложенных каталогов определяет
приложение по содержанию запроса; выбирать их вручную не требуется.
`train(intent, resume=True)` находит подходящую запись, в том числе после
запуска другого процесса. Одновременная запись одного состояния блокируется.
Исходный Python-код библиотеки находится в установленном пакете, а не в этих данных.

Рабочий каталог `context.directory` существует только во время вызова.
Файлы, которые должны пережить завершение процесса, необходимо передать
в `context.checkpoint` или `context.model`. Подробное описание и пример
чтения сохранённой диагностики приведены в [инструкции L5](../L5_training/external.md).

[Исходник ProjectStore](../../src/mission_planner/storage/local_project_store.py)
· [Общие операции Python](API.md) · [Типы входов и результатов](DATA.md).
