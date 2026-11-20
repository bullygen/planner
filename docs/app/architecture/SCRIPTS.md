# Пользовательская программа как отдельное задание

RunScript исполняет весь явно выбранный Python-файл через общую очередь.
Это зарегистрированная операция MSB `run_script` поставщика `aps.scripts`.
Её реализация находится в app; стандартная декларация и общий механизм
требований операции — в planner. Минимальный planner без app не предоставляет
исполнитель пользовательских скриптов.

Программа хранится обычными файлами личной Git-области. При применении файлы
из явного списка копируются в CAS, получают SHA-256 и общий immutable code_ref.
Объявление сохраняется обычным DataProduct `aps-script-1.0` в новой ревизии
через MSB configure. Ошибочный Python остаётся в файлах и личном запросе;
последняя принятая программа не заменяется. Правка соседнего личного файла,
не включённого в список, не меняет уже принятую программу.

## Подготовка в IDE

Создайте рабочую область во вкладке «Код»; вычислительный граф для этого
не обязателен. Скачайте файлы и откройте папку в редакторе с расширением APS.
Подключение описано в [руководстве рабочей области](WORKSPACES.md).

Сохраните `main.py` командой «APS: Сохранить файл на сервере». Пример ниже
читает принятый DataProduct `input` с полем data.value; создайте этот вход
в проекте либо замените программу собственным кодом.

```python
import json
import os
from pathlib import Path

from planner import MissionPlanner
from planner.storage.local_project_store import ProjectStore

context = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
store = ProjectStore(context['data_root'])
project = store.open(context['project_id'])
with MissionPlanner(project, artifact_store=store) as planner:
    value = planner.inspect(project.get_item('input'), get='data')['value']
Path(context['outputs']['answer']).write_text(json.dumps({'value': value}))
```

Это проверка передачи данных и Python API, без научной модели.
`data_root` относится к отдельной копии ProjectStore задания. Код не получает
серверную БД, каталог других проектов, launcher key или Podman socket.
Изменения этой копии не перезаписывают исходную ветвь: публикуются только
заявленные выходы программы и RunManifest.

Создайте `script.json` с собственными параметрами:

```json
{
  "files": ["main.py"],
  "entrypoint": "main.py",
  "argv": [],
  "environment": {},
  "inputs": {},
  "outputs": {
    "answer": {
      "path": "answer.json",
      "media_type": "application/json",
      "max_bytes": 8192,
      "json_schema": {
        "type": "object",
        "required": ["value"],
        "properties": {"value": {"type": "number"}},
        "additionalProperties": false
      }
    }
  },
  "seed": 3,
  "network": "none",
  "disk_bytes": 33554432,
  "log_bytes": 8192
}
```

Список files задаёт весь код и небольшие вспомогательные файлы. Сохраните
каждый выбранный файл командой APS. `inputs` именует ArtifactRef из разрешённой
исходной ревизии; их локальные read-only пути доступны в context.inputs.
Контекст также содержит seed, argv, code_directory и пути объявленных выходов.
Python argv передаётся списком без shell; environment допускает APS_USER_*.
Значения этих параметров сохраняются в версии программы. Bootstrap устанавливает
seed стандартного random; seed внешних моделей передаёт сам пользовательский код.

Выполните «APS: Применить программу» и задайте имя новой версии. Далее создайте
`run.json` с утверждённым администратором окружением и бюджетом:

```json
{
  "environment": {"id": "my-runtime", "revision": 1},
  "budget": null
}
```

ID — имя реально настроенного профиля; null использует текущий серверный
бюджет при подаче. «APS: Запустить принятую программу» закрепляет ревизию,
code_ref, входы, окружение и бюджет в JobEnvelope. Изменённые выбранные файлы
или script.json сначала нужно применить. Потерянный ответ повторяется с тем
же телом и Idempotency-Key. «Открыть результат задания» читает уже сохранённые
артефакты; закрытие IDE не отменяет принятый job.

## Исполнение и проверка выходов

Администратор настраивает [podman executor](../deployment/LAUNCHER.md) и
ресурсный pool с `executor: "podman"`. Прежние пулы мигрируют как process;
тип нельзя менять при действующих reservations. Процессный worker не может
забрать контейнерный pool или запрос с обязательным podman. Дополнительная
проверка повторяется перед dispatch и в offline executor.

Образ должен совпадать с image_ref закреплённого manifest окружения.
Read-only input mount содержит только подготовленные входы; код проверяется
по hash перед запуском. Python выполняется отдельным дочерним процессом внутри
контейнера. Planner импортируется из установленного wheel до добавления пути
пользовательского кода. Контейнерный gate и runtime-контекст не создаются
параметрами пользовательского HTTP-запроса.

stdout/stderr ограничены общим log_bytes. Ошибка Python, превышение логов,
отсутствующий/слишком большой выход, символьная ссылка или несовпадение JSON
схемы не дают успешной публикации. После stop proof collector снова проверяет
схемы, размеры, hashes и состав артефактов по исходному объявлению. Возвращается
DataProduct `aps-script-result-1.0` с именованными выходами и логами.

RunScript не разрешён как вложенный шаг PipelineDefinition: он требует
самостоятельное задание. RemotePlanner/JobHandle отказывают во вложенной подаче
и ожидании очереди из job. Обычный локальный MissionPlanner внутри программы
вызывает те же операции L1–L5. Программа может сама сохранять журнал своих
действий в объявленный выход; внешний MSB журнал фиксирует вызов RunScript.

## Пределы текущего контракта

Код: до 128 UTF-8 файлов, 512 KiB на файл и 8 MiB на комплект. Путь внутри
комплекта относительный, без `.git`, `.aps`, переходов к родителям и symlinks.
Entry point — `.py`; живые closures и состояния notebook не сериализуются.

Выходов от 1 до 64, до 64 MiB на файл. JSON metadata ограничены 1 MiB и
10000 узлами; большие массивы передаются отдельными бинарными артефактами.
Поддержан ограниченный Draft 2020-12: типы, properties/required, массивы,
числовые/размерные границы, enum/const и текстовые описания. Regex, рекурсия,
внешние ссылки и combinators отклоняются. Схема ограничена 32 KiB и глубиной 16.

Disk budget до 512 MiB проверяется монитором логических размеров input/work;
возможен overshoot между проверками. Это не hard filesystem quota. Логи
контейнерного транспорта дополнительно получают k8s-file max-size согласно
[документации Podman](https://docs.podman.io/en/v5.5.0/markdown/podman-run.1.html).
Реальная контейнерная, disk/GPU и нормативная performance приёмка остаются
отдельными gates. Измеренные fixture-протоколы не заменяют проверки на стенде.

Поддержан network=none и CPU-профиль. Debug job, произвольные networking/GPU
profiles, перенос живого Python checkpoint и whole-notebook execution остаются
незавершённой работой. Сам факт запуска пользовательского кода не подтверждает
физическую или научную правильность результата.

[Рабочая область](WORKSPACES.md) · [Декларативный Python](SOURCE.md) · [Очередь](JOBS.md)
