# Командная строка: проекты, расчёты и очередь

`mission-planner` использует те же типы объектов, операции MSB и хранилище,
что Python API и веб-интерфейс. Команда работает с локальным каталогом данных;
она не является клиентом удалённого HTTPS-сервера.
Команды ниже предназначены для установленной среды приложения.

## Выбор каталога и справка

Общий параметр `--data-root` ставится перед командой. Без него используется
`MISSION_PLANNER_DATA`, а если переменная не задана — `data` относительно
текущего каталога. Не смешивайте разные относительные пути в терминалах
веб-сервера и worker: они должны видеть одно хранилище.

```bash
mission-planner --help
mission-planner --data-root data catalogue
mission-planner --data-root data projects
mission-planner scenario antennaarray --help
```

`catalogue` выдаёт JSON с установленными типами, операциями, примерами,
моделями и описаниями полей. Названия подключённых модулей берутся из этого
каталога, а не из предполагаемого списка внутри инструкции.
`scenario` передаёт параметры после имени отдельному маршруту; поэтому
`--data-root` допустим и после `scenario antennaarray`. Если он задан в
обоих местах, внутренний параметр маршрута имеет приоритет.

Обычный вывод — JSON в stdout. Ошибки CLI печатаются в stderr.
Код завершения проверяется отдельно от содержимого результата: завершённая
операция может сохранить недопустимый физический вариант.

## Короткий расчёт антенной сети

```bash
mission-planner --data-root data scenario antennaarray --project antenna-notebook --options '{"scan_count": 1}'
```

Команда создаёт синтетическую задачу с одним сканом, сохраняет её,
ставит `evaluate` в очередь и запускает локальный worker для своего задания.
Это не только отправка запроса: терминал ожидает окончание.
Научная генерация в этом примере отключена; SOAP не требуется.

Ответ содержит `project_path`, `input_name`, `jobs`, `results`,
`result_name` и `receipt_path`. Для `PlanEvaluation` дополнительно выводятся
`feasible`, `objectives` и нарушения расписания. Служебные имена результата
можно скопировать из JSON для следующей операции; угадывать их не нужно.

Если вариант недопустим, `scenario` сохраняет результат и завершается
с кодом 2. Неудача выполнения задания также прерывает маршрут. Значения
показателей читаются вместе с единицами в самом сохранённом объекте,
а не только в кратком ответе команды.

## Собственная постановка и параметры операции

`--intent` принимает JSON именно того типа, который объявлен маршрутом:
для `antennaarray`, `spacecraft`, `svlbi` это `ExperimentIntent`,
для `training` — `ScenarioGeneratorConfig`. При `--intent` фабрика
учебного примера не вызывается. Вход можно получить через
`json.dumps(intent.to_dict(), ensure_ascii=False)` в блокноте.

```bash
mission-planner --data-root data scenario antennaarray --project my-network --intent network.json
mission-planner --data-root data scenario spacecraft --project my-spacecraft --intent mission.json --soap-root external/spacecraft/soap_runtime
mission-planner --data-root data scenario svlbi --project my-vlbi --intent session.json --soap-root external/spacecraft/soap_runtime
```

Файлы `network.json`, `mission.json` и `session.json` должны содержать
подготовленные вами входы; эти имена не обозначают поставляемые файлы.
`--soap-root` указывает на установленный runtime, а не на научные данные.
Для научного РСДБ нужна также полная ARIADNA и её входы.

`--operation` выбирает один шаг вместо последовательности по умолчанию.
`--attributes` — путь к JSON-объекту параметров этого шага. Например,
для ограниченного расчёта файл `parameters.json` может содержать:

```json
{
  "repair_limit": 0,
  "compute_budget": {
    "cpu_count": 1,
    "wall_time_s": 45,
    "simulator_calls": 20
  }
}
```

```bash
mission-planner --data-root data scenario antennaarray --project bounded-network --options '{"scan_count": 1}' --attributes parameters.json
```

Здесь ограничено реальное вычисление, а не длительность наблюдательного
сеанса. Запрос ещё должен пройти проверку доступных ресурсов.
Пределы и поведение продолжения описаны в [ресурсах](../deployment/RESOURCES.md).

Маршрут `training` без явной операции выполняет `dataset`, затем `train`.
При собственном входе параметры обучения обязательны:

```bash
mission-planner --data-root data scenario training --project my-training --intent generator.json --training-config training.json --attributes parameters.json
```

Для этого маршрута в `parameters.json` задавайте параметры подготовки данных
и общий `compute_budget`; `repair_limit` из предыдущего примера к нему не относится.
`--training-config` — имя параметра `--workflow-config` для обучающего маршрута.
При отдельном `--operation train` его настройки передаются через
`attributes.configuration`, без отдельного файла маршрута.
Состав модели, набора данных и этапов обучения описан в [L5](../training/README.md).
Запуск полной учебной последовательности не является простым чтением конфигурации.

## Операция над существующим объектом

```bash
mission-planner --data-root data run PROJECT OPERATION OBJECT --attributes parameters.json
mission-planner --data-root data jobs
```

Замените `PROJECT`, `OPERATION`, `OBJECT` идентификаторами своего проекта,
операции и входа. Без `--wait` команда только ставит задание в очередь.
Нужный worker или trainer должен работать отдельно.

С `--wait` запускается локальное выполнение именно созданного задания:

```bash
mission-planner --data-root data run PROJECT evaluate INTENT --attributes parameters.json --wait
```

`run --wait` завершается с кодом 1, если итоговый статус задания отличается
от `COMPLETE`. В отличие от сценарного маршрута эта общая команда не
интерпретирует `PlanEvaluation.feasible`: для физического вывода нужно
прочитать сам объект. В ответе задания `result_name` указывает его имя.

`create` и `demo` позволяют раздельно подготовить проект без расчёта:

```bash
mission-planner --data-root data create my-project --title 'Наблюдения сети'
mission-planner --data-root data demo my-project --scenario antennaarray --options '{"scan_count": 1}'
```

Существующий каталог `create` не перезаписывает. `demo` выводит созданный
объект с его `name`; это имя затем передаётся `run`.

## Управление и перенос

| Команда после `mission-planner --data-root data` | Действие |
| --- | --- |
| `jobs` | Прочитать очередь и результаты заданий |
| `job JOB pause` | Запросить паузу ожидающего или работающего задания |
| `job JOB resume` | Вернуть приостановленное задание в очередь |
| `job JOB cancel` | Запросить отмену ожидающего или работающего задания |
| `verify PROJECT` | Проверить связи и файлы сохранённого проекта |
| `export PROJECT bundle.zip` | Записать переносимый архив проекта |
| `import NEW_PROJECT bundle.zip` | Импортировать архив в новый проект |
| `clone PROJECT NEW_PROJECT` | Создать переносимую копию проекта |
| `replay PROJECT RUN --new-id REPLAY_PROJECT` | Повторить журнал расчёта в отдельном проекте |

`JOB` обозначает задание очереди, `RUN` — сохранённый расчёт. Для расчёта
из очереди используется тот же идентификатор. Replay исполняет операции
и может требовать значительных ресурсов. Экспорт и импорт не вычисляют
физическую модель повторно. При изменённой реализации повтор по умолчанию
отклоняется; `--allow-version-change` явно разрешает новый опыт, не удостоверяя
численного совпадения со старым результатом.

Запуск служб `serve`, `worker`, `bootstrap-admin`, парольный режим и TLS
описаны в [установке](../deployment/CONTAINER.md). API соответствующих
действий: [CLI](../../src/mission_planner/adapters/cli/__init__.py),
[сценарный запуск](../../src/mission_planner/app/scenario_runner.py),
[очередь](../../src/mission_planner/app/job_manager.py).

[Работа с проектом](README.md) · [Чтение результатов](RESULTS.md) ·
[Навигация](../README.md) · [Примеры](../TUTORIALS.md).
