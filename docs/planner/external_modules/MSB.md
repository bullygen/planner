# MSB: данные и операции проекта

MSB связывает операции с объектами проекта: программой наблюдений, расписанием и исполнением. Сохраните эти объекты, восстановите в Python и передайте следующей операции. Блокнот, CLI и браузер используют тот же маршрут.

Физические уравнения находятся в предметных модулях. MSB проверяет форму
данных, выбирает зарегистрированную операцию и ведёт журнал запросов.
Соответствие типов не подтверждает динамику аппарата или точность оценки
ПВЗ: это проверяют L2–L4. Основной пользовательский вход —
`MissionPlanner` и классы из `planner.domain`.

## Какие классы соединяются

| Тип MSB | Использование в планировщике |
| --- | --- |
| `BaseEntity` | Основа отдельных объектов: окон, целей, расписаний, результатов |
| `BaseContainer` | Именованная совокупность объектов, например `Goals` |
| `Project` | Основа `MissionProject`, общего корня опыта |
| `Super` | Реализация операции для поддерживаемых типов входов |
| `Manipulator` | Основа `MissionPlanner`, выполняющего зарегистрированные операции |
| `RequestJournal`, `RequestMetrics` | История запросов и затраты времени на операции |

Планировщик импортирует эти определения из публичного `msb_arch==3.3.0`.
Установка библиотеки сама по себе не подключает SOAP, ARIADNA или
конкретную антенную сеть. Набор вычислителей задаётся реестром приложения
и профилем соответствующего сценария.

## Поля объекта и согласованные изменения

Обязательные поля объявляются через `Annotated[T, NotNone()]` из MSB.
Проверка действует при создании, присваивании и восстановлении из JSON.
Значение по умолчанию удовлетворяет требованию; явный `None` отклоняется.
`NotNone()` допускает `0`, `False` и пустые коллекции. Для непустой строки
используется `NonEmpty()`, для чисел — `NonNegative()` или `Positive()`.
Неизвестные измерения и необязательные результаты сохраняют допустимый `None`.

<!-- example: runnable msb_annotated_fields -->
```python
from typing import Annotated
from msb_arch import BaseEntity, NonEmpty, NonNegative, NotNone, ValidationError

class MeasurementBatch(BaseEntity):
    channel: Annotated[str, NotNone(), NonEmpty()]
    count: Annotated[int, NotNone(), NonNegative()] = 0

batch = MeasurementBatch(name='batch', channel='receiver')
assert batch.count == 0
try:
    batch.count = None
except ValidationError:
    pass
else:
    raise AssertionError('Обязательное поле не допускает None')
assert MeasurementBatch.from_dict(batch.to_dict()).count == 0
```

В моделях APS нет отдельного валидатора обязательных полей.
Общий `Entity` добавляет к `BaseEntity` только поля `provenance` (происхождение
данных) и `payload_refs` (ссылки на вынесенные массивы). Они нужны общему
хранилищу и публикации результатов, а не механизму `Annotated`.
Связи между полями, конечность физических величин и предметные схемы
по-прежнему проверяются через `@invariant`.

Объект создаётся обычным конструктором Python. Он проверяет типы полей
и объявленные условия. Например, `TimeWindow` описывает полуоткрытое
окно в секундах относительно эпохи и требует:

$$
0\leq t_{\mathrm{start}}<t_{\mathrm{end}},
\qquad T=t_{\mathrm{end}}-t_{\mathrm{start}}>0.
$$

Время должно быть конечным. Ошибка в одном присваивании не должна оставлять
объект с перевёрнутыми границами. Для переноса короткого окна на большой
интервал используйте `set({...})`: обе границы меняются согласованно.
Последовательное присваивание сначала нового начала может временно
нарушить условие и поэтому отклоняется.

<!-- example: runnable msb_atomic_window -->
```python
from msb_arch import ValidationError
from planner.domain import TimeWindow

window = TimeWindow(name='observation', start_s=0, end_s=10)
try:
    window.start_s = 20
except ValidationError:
    pass
else:
    raise AssertionError('Недопустимая граница должна быть отклонена')
assert (window.start_s, window.end_s) == (0, 10)
window.set({'start_s': 20, 'end_s': 30})
assert (window.start_s, window.end_s) == (20, 30)
print('Длительность, с:', window.end_s - window.start_s)
```

Такое редактирование удобно для подготовки входов. Прямое изменение
Python-объекта не записывается как отдельный запрос `MissionPlanner`.
Для версионируемых входов проекта используется `configure`, для ручной
правки рассчитанного расписания — `edit`, после которого нужна новая
проверка. Подробнее — в [общих операциях](../architecture/API.md).

## `clone`, `to_dict` и `from_dict`

Для независимой копии предметного `BaseEntity` вызовите `clone()`. `to_dict()` возвращает сериализуемые данные. `Class.from_dict(data)` восстанавливает объект с проверкой полей. Для копии `MissionProject` восстановите полное описание проекта вместе с вложенными типами. JSON загружается как данные без исполнения Python.

<!-- example: runnable msb_restore_project -->
```python
import json
from planner.domain import MissionProject, TimeWindow

project = MissionProject(name='window-study')
project.add_item(TimeWindow(name='window', start_s=10, end_s=20))
document = json.loads(json.dumps(project.to_dict()))
restored = MissionProject.from_dict(document)
original = project.get_item('window')
copy = restored.get_item('window')
assert isinstance(copy, TimeWindow)
assert copy.to_dict() == original.to_dict() and copy is not original
copy.set({'start_s': 30, 'end_s': 40})
assert original.start_s == 10
separate = original.clone()
separate.end_s = 25
assert original.end_s == 20
```

`project.add_item(entity)`, `get_item(name)` и `get_items()` соответственно
добавляют объект, находят его по имени и дают список объектов корня.
Имена должны различаться внутри одного контейнера. Вложенные контейнеры
могут иметь одноимённые объекты. Поэтому полное положение объекта в проекте
важно при воспроизведении запросов.

Функция `fingerprint()` даёт машинный идентификатор содержания для сравнения
версий. Обычно его не нужно печатать в блокноте: достаточно сравнить
значения или прочитать предметные поля результата.
Восстановление JSON не выполняет заново физические расчёты и не обновляет
устаревшую проверку изменённого расписания.

## Вызов операции и объект ответа

Операции подключаются при создании `MissionPlanner(project, ...)`.
Обычный вызов, например `planner.schedule(intent)`, возвращает предметный
результат. При ошибке выполнения он поднимает исключение. Если нужно
обработать успех и ошибку одной ветвью программы, задайте
`raise_on_error=False` и прочитайте объект `Response`.

| Поле `Response` | Смысл |
| --- | --- |
| `ok` | Успешно ли выполнен программный запрос |
| `value` | Его результат с обычным раскрытием единственного возвращаемого значения |
| `error` | Сообщение ошибки, если запрос завершился неуспешно |
| `error_type` | Имя типа ошибки |

Тот же запрос можно представить словарём для
`planner.process_request(request)`: `operation`, `obj`, `attributes`.
Объект `obj` в этом Python-вызове передаётся непосредственно; способы
адресации в HTTP и файловом проекте имеют свои внешние оболочки.

<!-- example: runnable msb_request_and_response -->
```python
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject, TimeWindow

project = MissionProject(name='requests')
window = TimeWindow(name='window', start_s=3, end_s=9)
project.add_item(window)
planner = MissionPlanner(project, plugins=())
answer = planner.process_request({'operation': 'inspect', 'obj': window,
                                  'attributes': {'get': 'start_s'}})
assert answer.ok and answer.value == 3
assert planner.inspect(window, get='start_s') == answer.value
record = DataProduct(name='input', format_id='example', data={'value': 1})
planner.configure(project, entity=record.to_dict())
duplicate = planner.configure(project, entity=record.to_dict(), raise_on_error=False)
assert not duplicate.ok and duplicate.error_type == 'PlannerError'
assert len([item for item in project.get_items() if item.name == 'input']) == 1
print(duplicate.error)
```

Здесь `plugins=()` отключает предметные расширения: проверка данных и
общие операции не требуют научных моделей. Для обычного расчёта аргумент
опускается, чтобы подключить установленные расширения.

`Response.ok` и допустимость плана отвечают на разные вопросы. Операция
`schedule` может успешно вернуть `ScheduleCandidate` со статусом
`INFEASIBLE` и объяснением нарушений. Проверять нужно и результат запроса,
и предметные признаки: `plan.status`, `execution.success`, научные ранги
и ограничения выбранной модели.

## Новая версия входа и результаты вычислений

`planner.configure(project, entity=data)` создаёт новую именованную версию
разрешённого входного типа: например `ExperimentIntent` или `DataProduct`.
Существующее имя не перезаписывается. Готовые научные оценки и физически
подтверждённые блоки нельзя подменять произвольным JSON через эту операцию.

`planner.configure(project, entity=data)` создаёт версию `ModelSnapshot`.
Для изменения физических входов сохраните снимок под новым именем.

Результаты операций сохраняются через общую функцию `keep_result`.
Идентичное содержание переиспользуется, а новое содержание получает
отдельное имя. Если подключён `artifact_store`, крупные поля выносятся
в файлы. `planner.materialize(entity)` читает их через тот же механизм,
которым пользуются браузер и CLI. Без хранилища метод возвращает сам объект.
Форматы и перенос проекта описаны в [руководстве хранения](../architecture/STORAGE.md).

Опубликованные версии хранятся в индексе `published_versions`.
Проверка сохранности результата опирается на этот индекс и содержимое объекта.
Имя с суффиксом, похожим на хеш, само по себе не публикует вход.

## Последовательность связанных операций: `pipeline`

`planner.pipeline(steps, concurrent=False)` принимает словарь именованных
шагов. Каждый шаг содержит `operation`, вход `obj` и параметры операции.
Ссылка `@имя_шага` обозначает результат предыдущего шага; `after` задаёт
зависимость по порядку без передачи результата.

[Пример с физическими входами](../../../tutorials/workflows/10_science_workflow.py).

`run.of(name)` возвращает результат нужного шага, `run.output` — последнего,
`run.failed` — имена неуспешных запросов. Ошибка шага не позволяет исполнить
зависящую от него ветвь. Однако предметный недопустимый результат с успешным
программным ответом сам по себе не является ошибкой запроса.

`pipeline` выполняется в текущем процессе Python. Он не превращает блокнот
в задание серверной очереди. Параметры очереди, пределы памяти, отмена и
повтор задания относятся к [вычислительным операциям приложения](../architecture/API.md).

## Журнал: `history` и `DurableJournal`

`planner.history(name=None, changed_only=False)` возвращает записи от старых
к новым. `name` ограничивает выборку именем входного объекта;
`changed_only=True` оставляет запросы, изменившие его содержание.
Запись содержит операцию, имя и положение входа в проекте, параметры,
успех, сообщение ошибки и длительность запроса.

Журнал фиксирует также неуспешные запросы. Прямое присваивание Python-полю
в обход операций не становится отдельной записью. Вложенные операции
могут дать несколько записей на один высокоуровневый вызов.
Журнал не заменяет телеметрию, исходные научные файлы или проект.

Без `journal_path` записи хранятся в памяти. Если передан путь,
`DurableJournal` сохраняет их после каждого завершённого запроса, включая
ошибки. При создании нового планировщика с тем же путём журнал читается
с диска, но объекты проекта нужно восстановить отдельно.

<!-- example: runnable msb_durable_history -->
```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject

with TemporaryDirectory() as directory:
    path = Path(directory) / 'requests.json'
    project = MissionProject(name='saved-requests')
    planner = MissionPlanner(project, plugins=(), journal_path=path)
    data = DataProduct(name='input', format_id='example', data={'value': 2})
    planner.configure(project, entity=data.to_dict())
    failed = planner.configure(project, entity=data.to_dict(), raise_on_error=False)
    assert not failed.ok
    entries = planner.history()
    assert [entry['status'] for entry in entries] == [True, False]
    assert len(planner.history(changed_only=True)) == 1
    assert json.loads(path.read_text()) == entries
    restored = MissionProject.from_dict(project.to_dict())
    reopened = MissionPlanner(restored, plugins=(), journal_path=path)
    assert reopened.history() == entries
    counts = planner.metrics.snapshot()['configure']
    assert counts['calls'] == 2 and counts['failures'] == 1
    print('Вызовы и ошибки:', counts['calls'], counts['failures'])
```

В API планировщика `journal` — объект, а `history()` — единый способ читать
его записи независимо от способа хранения. `planner.metrics.snapshot()`
возвращает для каждой операции `calls`, `failures`, `total_seconds`,
`mean_seconds` и `slowest_seconds`. Это затраты реального времени запросов,
а не секунды моделируемой миссии, процессорное время или расход памяти.

## Повтор операций: `replay`

<!-- example: signature planner:MissionPlanner.replay -->
```python
planner.replay(journal=None, skip_failures=True, concurrent=False)
```

Можно передать список записей, `RequestJournal` или `DurableJournal`.
Без аргумента берутся текущие записи. Планировщик передаёт MSB данные
журнала без ссылок на живые объекты исходной сессии. Запросы исполняются
последовательно в проекте **принимающего** планировщика.

Обычный способ независимого повторения — создать другой проект в состоянии
перед записанными операциями. Он должен иметь необходимые исходные объекты
и соответствующие имена. Повтор на уже изменённом проекте может снова
запустить физический расчёт или получить конфликт имени создаваемого входа.
Это выполнение операций, а не просмотр сохранённого результата.

<!-- example: runnable msb_replay_separate_project -->
```python
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject

original = MissionPlanner(MissionProject(name='reproducible-project'), plugins=())
original.configure(original.project, entity=DataProduct(
    name='input', format_id='example', data={'value': 7}).to_dict())
before = original.project.to_dict()
entries = original.history()
replica = MissionPlanner(MissionProject(name='reproducible-project'), plugins=())
replayed = replica.replay(entries)
assert replayed.failed == []
assert replica.project.to_dict() == before
changed = replica.project.get_item('input').clone()
changed.name = 'changed-input'
changed.data['value'] = 8
replica.configure(replica.project, entity=changed.to_dict())
assert original.project.to_dict() == before
assert original.history() == entries
```

`skip_failures=True` пропускает запросы, неуспешные в исходном журнале.
Он не гарантирует успех остальных запросов в новом окружении.
Параметр `concurrent` не меняет последовательный порядок воспроизведения
сессии. Ответ имеет тот же интерфейс результатов, что и `pipeline`.

Для физического повторения нужны те же исходные данные, модели и явно
сохранённые случайные начальные значения. Один журнал не содержит файлы
эфемерид, данные атмосферы или двоичные модули. Полный перенос выполняется
с помощью [хранилища проекта и его архива](../architecture/STORAGE.md).

## Сведения об установленном API: `get_catalogue`

`planner.get_catalogue()` возвращает описание существующей модели,
операций, полей, задач и вычислителей. Это данные для редакторов и
инструментов Python. Они не требуют HTML-справки и не заменяют пояснения
физического смысла функций.

<!-- example: runnable msb_available_operations -->
```python
from planner import MissionPlanner
from planner.domain import MissionProject

planner = MissionPlanner(MissionProject(name='api-catalogue'), plugins=())
catalogue = planner.get_catalogue()
assert {'model', 'operations', 'fields', 'field_descriptions', 'tasks'} <= catalogue.keys()
assert 'TimeWindow' in catalogue['fields']
assert 'start_s' in catalogue['fields']['TimeWindow']
assert 'schedule' in planner.get_supported_operations()
print(catalogue['fields']['TimeWindow']['start_s'])
```

`describe_operations()` и `describe_model()` дают соответствующие части
описания MSB. Наличие общей операции `schedule` в списке ещё не означает,
что выбранный без плагинов планировщик располагает физическим движком
конкретного прибора.

## Добавление предметного шага: `ProjectTask`

Шаг регистрируют через `ApplicationPlugin(tasks=(...,))` и вызывают через
`planner.run_task`. В проекте хранится имя установленного шага. Код предоставляет
доверенный пакет. Для обычного шага с одним обработчиком достаточно функции.

Например, для чтения окна импортируйте `project_task` из `planner.ports.tasks`.
У функции `duration(context, obj, attributes)` укажите декоратор
`@project_task('example_window_duration', ('timewindow',), (dict,), read_only=True)`.
Первый кортеж перечисляет имена допустимых типов входа в нижнем регистре,
второй задаёт типы результата. В теле функции верните
`{'duration': obj.end_s - obj.start_s, 'unit': 's'}`.
В `tasks` передайте `(duration,)`. Вызовите
`planner.run_task(window, task='example_window_duration')`. Параметры передаются
в `attributes`, текущий планировщик доступен как `context.planner`.
Для шага с публикацией используйте `context.keep(entity)`.
[Примеры с привязками моделей](../../../src/planner/plugins/experiment/system_tasks.py)
показывают ограничения на формат входа и публикацию результата.

Если разным входам нужны разные обработчики, свои проверки допуска или бюджет,
объявите класс `ProjectTask` с именем `TASK` и методами
`run_<имя_типа_в_нижнем_регистре>(self, obj, attributes)`.
Ниже приведено то же чтение окна через класс. Выберите один вариант регистрации
для данного имени.

<!-- example: runnable msb_registered_project_task -->
```python
from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.domain import MissionProject, TimeWindow
from planner.ports.tasks import ProjectTask
from planner.ports.operation import object_schema

class WindowDuration(ProjectTask):
    """Прочитать длительность заданного пользователем окна в секундах."""
    TASK = 'example_window_duration'
    READ_ONLY = True
    PARAMETERS_SCHEMA = object_schema()
    RESULT_TYPES = (dict,)
    RESULT_SCHEMA = object_schema({'duration': {'type': 'number'}, 'unit': {'const': 's'}},
                                  required=('duration', 'unit'))

    def run_timewindow(self, obj, attributes):
        return {'duration': obj.end_s - obj.start_s, 'unit': 's'}

project = MissionProject(name='local-extension')
window = TimeWindow(name='window', start_s=20, end_s=35)
project.add_item(window)
plugin = ApplicationPlugin(name='window-example', tasks=(WindowDuration,))
planner = MissionPlanner(project, plugins=(plugin,))
result = planner.run_task(window, task='example_window_duration')
assert result == {'duration': 15, 'unit': 's'}
assert len(project.get_items()) == 1
assert planner.history()[-1]['operation'] == 'run_task'
print(result)
```

`READ_ONLY=True` означает, что шаг возвращает представление существующих
данных. Его `keep` не может сохранить новый результат. Для вычислительного
шага `self.keep(entity)` использует общую границу сохранения, а
`self.engine(kind, snapshot)` выбирает модель из профиля сценария.

`INPUT_FORMATS` может ограничивать допустимые `format_id` входного типа.
Методы `submission_budget` и `execution_requirements` описывают требования
к постановке шага в очередь, если они нужны. Возвращаемый ими бюджет
проверяется приложением; сам прямой вызов из блокнота не создаёт отдельный
процесс с такими ограничениями.

Обе формы попадают в единый каталог и выполняются через MSB. Перед вызовом
перехватчик проверяет тип, допустимый формат и закрытую схему параметров.
Для класса эти ограничения задают `INPUT_FORMATS` и `PARAMETERS_SCHEMA`,
для функции — `input_formats` и `parameters_schema` в декораторе.
В сведения о происхождении входят файлы обработчика и общего контекста.
Шаг получает проверенные переносимые значения. Например, кортеж путей превращается в список строк,
как при отправке через очередь. Объекты MSB, например обученная модель,
сохраняют свой тип. Лишнее поле для `WindowDuration` будет отклонено
до вызова `run_timewindow`. Для связи между полями используйте
`validate_parameters`. Измерения, единицы и допустимость физической модели проверяет поставщик.

При изменении `DataProduct` инвариант MSB заново проверяет данные. Допускается
повторно использовать результат проверки **самой схемы**, если совпадает её содержимое.
Изменение обязательного поля схемы или значения объекта проверяется и при
восстановлении из проекта. Внешние ссылки не загружаются.

## Ошибки и границы ответственности

| Ошибка | Что означает для вызывающего кода |
| --- | --- |
| `ValidationError` и его подтипы MSB | Неверный тип, поле или нарушенное условие данных |
| `0220_CONFIG_NAME_EXISTS` | Новая версия входа получила уже занятое имя |
| `0223_CONFIG_TYPE_FORBIDDEN` | Этот результат нельзя создать через редактор входов |
| `0888_PLAN_RECHECK_REQUIRED` | Заявленная проверка блока требует реального расчёта |
| `0794_OPERATION_INPUT_UNSUPPORTED` | Шаг не принимает данный тип или формат |
| `1489_TASK_READ_ONLY` | Представление попыталось сохранить новый объект |
| `0376_ENGINE_UNAVAILABLE` | Для выбранного шага нет необходимого вычислителя |

Ошибку данных следует исправлять во входе, а физическое нарушение —
разбирать по предметному результату соответствующего слоя. Журнал запросов
помогает найти выполненную операцию, но не определяет физическую причину
вместо её диагностических данных.

Связующий код: [MissionPlanner и DurableJournal](../../../src/planner/runtime/runs/manipulator.py),
[сохранение результата](../../../src/planner/runtime/runs/results.py),
[общие операции](../../../src/planner/operations/workflow.py),
[ProjectTask](../../../src/planner/ports/tasks.py).
[Навигация по примерам](../TUTORIALS.md), [Форматы данных](../architecture/DATA.md).
