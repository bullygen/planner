# Планирование научных наблюдений

Программа соединяет выбор параметров опыта, построение расписания,
физическое исполнение и оценивание научных данных. Python, командная строка
и браузер используют общие объекты и операции MSB.

- [Руководство](docs/README.md).
- [Текущее состояние и оставшиеся работы](docs/PROGRESS.md).
- [Python-примеры для блокнота](docs/TUTORIALS.md).
- [Установка в контейнере](docs/deployment/CONTAINER.md).
- [Лёгкая библиотека `planner` и отдельный пакет приложения](docs/deployment/LIBRARY.md).
- [Внешние библиотеки](docs/external_modules/README.md).
- [Образ результата и техническое задание](docs/temporary/goal/README.md).

Соберите опыт через [Python API](docs/architecture/API.md) или начните
с самостоятельного примера, в котором все входы заданы прямо в коде:

```bash
python tutorials/antenna/18_plugin_example.py
```

Для очереди передайте свой сохранённый вход:

```bash
mission-planner scenario my-experiment --intent input.json --operation evaluate --data-root data
```

Подпись опыта не выбирает скрытый сценарий внутри библиотеки.
Научные модели подключаются явно. Для динамики аппарата используется SOAP
через SoapAdapter; для научных задержек РСДБ — полная внешняя ARIADNA.
Исходники находятся в `src` и `external`, данные — в `data`, примеры — в `tutorials`.
