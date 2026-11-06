# Запуск из командной строки

Команда `scenario` загружает задачу, сохраняет её в проекте, запускает
объявленные операции через очередь и печатает сведения о результате.

```bash
mission-planner scenario antennaarray --data-root data --options '{"scan_count": 1}'
mission-planner scenario antennaarray --help
mission-planner scenario spacecraft --intent mission.json --data-root data
mission-planner scenario svlbi --intent session.json --data-root data
mission-planner scenario training --intent generator.json --training-config training.json --data-root data
```

Для аппарата нужен установленный SOAP и его данные. Параметр `--soap-root`
указывает на код установки, а `--data-root` — на общее хранилище программы.
Для собственного входа обучения конфигурация обучения задаётся явно.

`--operation` выбирает отдельную операцию, `--attributes` — JSON её параметров.
Существующий объект проекта можно передать команде `run`:

```bash
mission-planner --data-root data run PROJECT OPERATION OBJECT --attributes parameters.json --wait
```

`PROJECT`, `OPERATION` и `OBJECT` заменяются именами из вашего проекта.
`--wait` запускает локальное выполнение созданного задания. На сервере
вычислительные процессы могут работать отдельно.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [adapters.cli](../../src/mission_planner/adapters/cli/__init__.py) | `output`, `parser`, `main`, `dispatch` |
| [app.scenario_runner](../../src/mission_planner/app/scenario_runner.py) | `execute_operation`, `run`, `main` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
