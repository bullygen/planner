# Планирование научных наблюдений

Программа соединяет выбор параметров опыта, построение расписания,
физическое исполнение и оценивание научных данных. Python, командная строка
и браузер используют общие объекты и операции MSB.

- [Библиотека planner: API, модели и примеры](docs/planner/README.md).
- [Приложение app: сервер и эксплуатация](docs/app/README.md).
- [Текущее состояние и оставшиеся работы](docs/app/PROGRESS.md).
- [Python-примеры для блокнота](docs/planner/TUTORIALS.md).
- [Установка в контейнере](docs/app/deployment/CONTAINER.md).
- [Установка библиотеки `planner`](docs/planner/deployment/LIBRARY.md).
- [Внешние библиотеки](docs/planner/external_modules/README.md).
- [Образ результата и техническое задание](docs/temporary/goal/README.md).

Соберите опыт через [Python API](docs/planner/architecture/API.md) или начните
с самостоятельного примера, в котором все входы заданы прямо в коде:

```bash
python tutorials/antenna/18_plugin_example.py
```

Для очереди передайте свой сохранённый вход:

```bash
mission-planner scenario my-experiment --intent input.json --operation evaluate --data-root build/aps
```

Подпись опыта не выбирает скрытый сценарий внутри библиотеки.
Научные модели подключаются явно. Для динамики аппарата используется SOAP
через SoapAdapter; для научных задержек РСДБ — полная внешняя ARIADNA.
Исходники находятся в `src` и `external`, данные — в `data`, примеры — в `tutorials`.
