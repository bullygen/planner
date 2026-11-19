# Проверки planner и app

`tests/planner` проверяет библиотеку: модели, физику, локальный MissionPlanner,
операции, хранение, replay и установленных провайдеров. `tests/app` проверяет
очередь, HTTP, права, deployment и интерфейс приложения.

У каждой группы свой pytest-конфиг и команда запуска:

```bash
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- -q tests/planner/runtime/test_msb_public_contract.py
python3 scripts/local_check.py -- build/checks/app/venv/bin/python -I scripts/app/check_tests.py -- -q tests/app/server/test_queue_store.py
```

Как подготовить окружения: [planner](../docs/planner/deployment/TESTING.md)
и [app](../docs/app/deployment/TESTING.md).

App использует установленный wheel planner. Его тесты не добавляют `src/planner`
в import path и не импортируют тестовые модули библиотеки. Нужные входные
фикстуры находятся внутри соответствующей группы; они не входят в runtime wheel.

Команды по умолчанию проверяют установленный пакет. `--mode source` явно
включает исходники только проверяемого компонента; в режиме app библиотека
всё равно остаётся установленной зависимостью. Обе группы запускаются
раздельно, с явным каталогом или node IDs. Это также исключает неявный
collection вне проекта из-за специальных символов в пути checkout.

Для полного прогона используйте `check_batches.py` своего компонента:
collection → prepare → каждый run --index отдельно → report. Исторические
timings служат только разбиению; успех подтверждают новые JUnit-протоколы.
Общий механизм находится в `scripts/checks`, ресурсный guard —
в `scripts/local_check.py`. Ограничения guard не меняются.
