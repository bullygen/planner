# Посткриогенная программа

[Программа КА](README.md) · [Требование §29](../../sources/requirements/vision_spacecraft.md)

Посткриогенная программа АЯГ в режиме КРСДБ **отключена**. Каталог целей,
манёвр возвращения через Луну и новая орбита около L2 пока не определены.
Текущую орбиту холодной программы нельзя выдавать за post-cryo орбиту.

В `ScenarioSnapshot.config.post_cryo` сохраняется описание:

```json
{
  "program": "post_cryo_agn_svlbi",
  "enabled": false,
  "blockers": [
    "target_catalog_missing",
    "post_cryo_orbit_missing"
  ]
}
```

Отсутствие поля означает то же отключённое состояние. Если поле задано,
оно должно соответствовать [JSON Schema](../../../src/mission_planner/scenarios/spacecraft/schemas/spacecraft-post-cryo-1.0.json).
Неполный контракт, строка вместо boolean, удаление блокеров и посторонние
поля отвергаются с `POST_CRYO_CONFIG_INVALID`. `enabled=true` отвергается с
`POST_CRYO_DISABLED`, в том числе при наличии непустых строк с именами
орбиты и каталога. Эта версия ПО не имеет операции включения программы.

В GUI описание находится во вкладке конфигурации у полей `config.post_cryo`;
встроенный пример КА содержит этот блок. Для текущей работы оставьте
`enabled=false` и планируйте холодную программу. Наличие отключённого блока
не добавляет целей и не запускает расчёт орбиты.

Python-интерфейс:

```python
from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import (
    disabled_program, validate_post_cryo,
)

config = {"post_cryo": disabled_program()}
assert validate_post_cryo(config)["enabled"] is False
```

Проверка действует при распределении миссии, независимой проверке ручного
расписания, создании переходных callbacks L2 и перед исполнением L3.
`tests/spacecraft/test_post_cryo_contract.py` проверяет эти границы без SOAP, генерации
каталога, расчёта траектории или обучения. После определения настоящих
исходных данных потребуются собственный контракт программы и его проверка;
добавление случайного файла не снимает текущих ограничений.
