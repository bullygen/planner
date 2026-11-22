# Установить библиотеку planner

Дистрибутив `asc-mission-planner` импортируется как `planner`. В нём находятся
MSB-объекты, операции, локальный `MissionPlanner`, `ProjectStore`, CAS и replay.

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

Для установки готового wheel из этого комплекта одной командой выполните
`bash deploy/aps-install.sh --profile library --prefix ~/venvs/aps-planner`.
Интерпретатор будет доступен по пути `~/venvs/aps-planner/active/bin/python`.
Установщик проверяет хеш wheel, импорт и локальную операцию MSB перед
переключением `active`. Повтор с тем же wheel проверяет действующий venv.
Для автономной установки передайте `--wheelhouse` с wheel зависимостей
вашей платформы. Конкретную сборку planner можно выбрать через `--wheel`.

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

Минимальная установка не содержит штатные научные движки. Каталог показывает
их недостающие зависимости; обращение к отсутствующему движку возвращает
`ENGINE_UNAVAILABLE`. Общие операции и отдельно установленный пользовательский
провайдер остаются доступны. `plugins=()` явно выбирает только общую поверхность MSB.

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
