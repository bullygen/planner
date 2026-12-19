# Установить библиотеку planner

Импортируйте `asc-mission-planner` как `planner`. Пакет содержит объекты MSB, операции, локальный `MissionPlanner`, `ProjectStore`, CAS и replay.

Для локального Python не нужны приложение, Node.js, PostgreSQL или GPU.
Используйте Python 3.12 или новее и отдельное окружение. Из корня checkout:

```bash
python3 -m venv ~/venvs/aps-planner
~/venvs/aps-planner/bin/python -m pip install .
```

Сборка из исходников требует C++17-компилятор для существующего ресурсного
модуля. Установка готового совместимого wheel его не требует: передайте путь
к `asc_mission_planner-…whl` вместо точки. Wheel содержит необходимые схемы
и сведения о происхождении; веб-ресурсы в него не входят.

Установите wheel командой `bash deploy/aps-install.sh --profile library --prefix ~/venvs/aps-planner`. Интерпретатор находится в `~/venvs/aps-planner/active/bin/python`. Перед переключением `active` установщик проверяет хеш wheel, импорт и операцию MSB. Повтор с тем же wheel проверяет действующий venv. Для автономной установки укажите `--wheelhouse` с зависимостями платформы. Для выбора сборки planner укажите `--wheel`.

## Запустить проект без приложения

Сохраните рядом два файла одного [сценария](../TUTORIALS.md). В терминале перейдите в их каталог и запустите `~/venvs/aps-planner/bin/python -I main.py`. Команда сразу начинает расчёт. Все параметры научной постановки задаются в Python. Пути зависят от конкретной машины.

| Переменная окружения | Когда её задавать |
| --- | --- |
| `PLANNER_EPHEMERIS` | Для расчёта задержек ARIADNA укажите путь к эфемериде JPL, закреплённой в мире. |
| `PLANNER_EOP` | Для своей установки C04 укажите файл. Таблицы ARIADNA ищутся рядом с ним. По умолчанию используется каталог пакета данных. |
| `PLANNER_SOAP_FILES` | Если таблицы SOAP установлены отдельно, укажите сам каталог `Files`. |
| `PLANNER_DATA_ROOT` | Выберите место для проектов, результатов и весов. По умолчанию это `results` для основного расчёта и `study` для серии. |
| `PLANNER_PROJECT` | Укажите постоянное имя для возобновления опыта с теми же входами. Уберите переменную для независимых запусков. |

Если в мире указана версия научной таблицы, путь должен вести к файлу с тем же содержимым. Для [S07](../experiment/scenarios/decision_model.md) установите также внешний модуль Decision Transformer. Встроенные в мир траектории позволяют выполнить этот сценарий самостоятельно.

## Проверить установку в интерпретаторе

<!-- example: runnable minimal_installed_planner -->
```python
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject

project = MissionProject(name='my-project')
planner = MissionPlanner(project, plugins=())
planner.configure(project, entity=DataProduct(
    name='measurement', format_id='my-measurement-1.0',
    data={'flux_jy': 1.25},
).to_dict())
assert planner.inspect(project.get_item('measurement'), get='data') == {'flux_jy': 1.25}
planner.close()
```

Для штатных моделей нужны SciPy и Astropy. Без них доступны общие операции
MSB и отдельно установленные плагины. Укажите `plugins=()`, если нужны только
общие операции.

При неполной установке проверьте `planner.get_catalogue()['providers']['aps.builtin']`.
Поле `missing_modules` показывает, каких модулей нет. Например, без
`asc-soap-adapter` можно составить наземное расписание с GDS и выполнить его
с моделью антенны. Выбор двойника SOAP вернёт `0376_ENGINE_UNAVAILABLE`.
Если адаптер установлен, но при запуске КА получен `1838_SOAP_RUNTIME_UNAVAILABLE`,
проверьте исполняемый файл SOAP и сведения об активной сборке.

Extra `models` устанавливает зависимости существующего набора физических
плагинов; `training` добавляет PyTorch, `publication` — Parquet, `test` — средства
проверки. Сначала подготовьте закреплённые GDS/SoapAdapter по
[инструкции внешних зависимостей](DEPENDENCIES.md), затем устанавливайте
`.[models]` в то же окружение. Отдельные туториалы требуют также своих внешних
пакетов, каталогов и runtime. Установка extra не подтверждает наличие научных входов.

Extra `remote` добавляет HTTP-клиент. [RemotePlanner](../architecture/REMOTE.md)
отправляет заявки в серверную очередь; синхронный `MissionPlanner` сохраняет
локальную семантику. Обычный импорт planner не загружает HTTP-клиент.

Установка серверной оболочки описана в [документации app](../../app/deployment/LIBRARY.md).

Новый стабильный импорт: `from planner import MissionPlanner`. Внешние
расширения объявляют `planner.plugins`. Загрузчик также читает прежнюю группу
`mission_planner.plugins`, но старый Python-пакет с импортами `mission_planner`
нужно пересобрать: compatibility wheel не поставляется. Сохранённые короткие
имена MSB-типов не менялись, и открытие прежнего проекта не запускает модели.
