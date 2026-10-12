# ASC Mission Planner

Планировщик научных экспериментов на MSB с четырьмя вычислительными уровнями:
выбор параметров эксперимента, допустимое расписание GDS, исполнение цифровым
двойником, генерация измерений и научная оценка. Python API, CLI и русский
веб-интерфейс используют одни операции и форматы проектов.

Сценарии: наземная антенная сеть, космический аппарат, космическая РСДБ;
обучающий workflow строится поверх задач этих сценариев. Текущее покрытие и
незавершённые части перечислены в [IMPLEMENTATION.md](docs/audit/IMPLEMENTATION.md);
пораздельная сверка требований ведётся в [REQUIREMENTS_AUDIT.md](docs/audit/REQUIREMENTS_AUDIT.md).
Наличие модуля не означает научную валидацию соответствующей аппаратуры.
Подробное задание для продолжения разработки: [docs/GOAL.md](docs/GOAL.md).

## Развёртывание на сервере

Желаемый рабочий путь реализован launcher-командой:

```bash
python3 deploy/deploy.py up --config server.json
```

Она получает проект внутри Podman по SSH deploy key (`clone` либо
`pull --ff-only`), собирает приложение и закреплённые внешние зависимости,
проверяет сборку и запускает web/worker/trainer через rootless Quadlet.
Ключ Git доступен только временному fetcher-контейнеру. Постоянные проекты
и native SOAP installation находятся под `<install_root>/data/`.
При переносе одного launcher-файла на сервер команда из его каталога —
`python3 deploy.py up --config server.json`.

Первоначальная подготовка host, deploy key, HTTPS, bootstrap admin и SOAP
inputs описана в [полной серверной инструкции](docs/deployment/SERVER.md).
Конфигурация: [server.example.json](deploy/server.example.json).
В GUI **«Ресурсы»** задаются RAM, CPU и время новых расчётов/обучения.
Администратор меняет допустимые бюджеты в пределах выделенных контейнерам
ресурсов; 1 ГиБ — настройка локальных проверок, не предел ПО.
См. [управление ресурсами](docs/deployment/COMPUTE_BUDGETS.md).
На рабочей машине Podman отсутствует; серверная приёмка с logout/reboot
остаётся отдельной проверкой на целевом сервере.

## Python и CLI

В уже подготовленной проектной среде или builder-контейнере:

```bash
mission-planner --data-root ./data create demo --title 'Учебная антенная сеть'
mission-planner --data-root ./data demo demo --scenario antennaarray
mission-planner --data-root ./data run demo evaluate antenna-demo --wait
mission-planner --data-root ./data verify demo
```

Команда `run` фиксирует вход проекта и создаёт durable job. `--wait` запускает
локальный worker до выполнения этой задачи. Для сервера worker — отдельный
сервис, браузер только управляет очередью.

```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antennaarray import demo_intent

project = MissionProject(name="example")
intent = demo_intent(seed=42, scan_count=4)
project.add_item(intent)
planner = MissionPlanner(project)
result = planner.evaluate(intent)
print(result.feasible, result.objectives)
```

Учебные станции, источники и шумы явно синтетические. Для инженерной и научной
приёмки требуются измеренные конфигурации, каталоги и reference данные.

## Исходники и версии зависимостей

- [sources.lock.json](external/dependency_manifests/sources.lock.json): URL и exact commits GDS, SOAP, SRP, HighFive, HiGHS.
- [external/](external/README.md): Git checkout и общая папка `dependency_manifests/` для всех lock-файлов.
- [requirements.lock](external/dependency_manifests/requirements.lock): закреплённые Python packages.
- [soap-assets.lock.json](external/dependency_manifests/soap-assets.lock.json): hashes научных inputs и native libraries.
- [DEPENDENCIES.md](docs/deployment/DEPENDENCIES.md): получение, сборка, проверка и обновление.

Проверка checkout:

```bash
python scripts/dependencies.py status
```

Runtime не скачивает зависимости и не обновляет SOAP автоматически. Смена
реализации меняет provenance/cache identity; продолжение расчёта с другой
реализацией требует нового run.

Служебные метаданные пакета `asc_mission_planner.egg-info` создаются в
`build/metadata/`. Их не нужно хранить рядом с декларациями зависимостей.

## Документация

Начните с [оглавления документации](docs/README.md). В нём отдельно собраны
установка, работа в интерфейсе, планирование, сценарии, разработка и текущий аудит.

- [Развёртывание и ресурсы](docs/deployment/README.md).
- [Руководства по четырём сценариям](docs/scenarios/README.md).
- [Совместимость действий и общие ресурсы](docs/planning/CONCURRENT_ACTIONS.md).
- [Контракты и разработка модулей](docs/development/README.md).
- [Соответствие требованиям и границы проверки](docs/audit/README.md).

## Проверки

Полный набор предназначен для вычислительного сервера/build контейнера:

```bash
python -m pytest -q
python -m pip check
```

На текущей машине разработки полные сценарии и полный pytest запрещены:
только короткие выбранные контракты через `scripts/local_check.py`, RAM 1 GiB,
без обучения и native SOAP. [Границы проверки и продолжение работы](docs/GOAL.md).

Проверки охватывают MSB сохранение/журнал, ограничения и GDS, физические балансы,
научные метрики, checkpoint, файловые границы, очередь процессов и web security.
Реальная сборка SOAP отдельно запускает native certificates. Полный список
состояния и ограничения приёмки — в `docs/audit/IMPLEMENTATION.md`.

Обучение L1/L2 и учебный CPU запуск: [docs/scenarios/training/TRAINING.md](docs/scenarios/training/TRAINING.md).
Сравнение learned L1 и раздельные допуски моделей: [docs/scenarios/training/L1_BENCHMARK.md](docs/scenarios/training/L1_BENCHMARK.md).
Метрики, калибровка и сравнение с предыдущей моделью: [docs/scenarios/training/BENCHMARK_REPORT.md](docs/scenarios/training/BENCHMARK_REPORT.md).

[Мягкие ограничения и предпочтения расписания](docs/planning/SOFT_CONSTRAINTS.md)

[Обязательные формулы, предшествование и вложенные блоки](docs/planning/HARD_CONSTRAINTS.md)

[Поиск начала целого блока и подготовка задачи из расписания](docs/planning/BLOCK_SEARCH.md)
