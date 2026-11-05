# КА: Single Dish

Предварительно установите и сертифицируйте SOAP по
[DEPENDENCIES.md](../../docs/deployment/DEPENDENCIES.md). Runtime ничего не скачивает.

```bash
python -m scenarios.spacecraft --data-root data
```

По умолчанию пример содержит два наблюдения по 1200 s в одной учебной
ориентации. Для проверки программной цепочки можно сократить экспозицию:

```bash
python -m scenarios.spacecraft --data-root data --options '{"exposure_s": 3, "scan_count": 2}'
```

Короткий запуск не соответствует требованию двадцатиминутной научной
экспозиции и не удостоверяет полётную динамику. Каталог 1000 целей создаёт
`mission_planner.scenarios.spacecraft.spacecraft.generate_catalogue`; этот короткий
пример не выдаётся за годовую программу по всему каталогу.

Модули:

- L1 — общие `plugins/outer`, цели расхода ресурсов/выполнения программы из intent.
- L2 — `gds_adapter.py` и **spacecraft_callbacks.py**: причинный replay полного
  префикса SOAP, внешние длительности, явные служебные переходы.
- L3 — `plugins/twin/spacecraft/soap_twin.py`, `geometry.py`, `resources.py`,
  `native/resource_core.cpp`: ориентация, маховики, АКБ, память, тепло, топливо.
- L4 — `plugins/science/spacecraft/spacecraft.py`: exposure/completion proxy, разрешённый
  исходным видением; физический SNR приборов не подменяется выдуманной метрикой.

Собственная задача: `--intent mission.json --project my-mission`. Явный путь к
установке: `--soap-root /data/system/simulators/soap`. Параметры SOAP и модели
ресурсов входят в snapshot; payload/native output сохраняют provenance.
Настройка бюджета: `--attributes budget.json`, содержащий `compute_budget`.

Фиксированные планы и защищённое прошлое описаны в
[HIERARCHY.md](../../docs/planning/HIERARCHY.md). Переходы проверяются реальным SOAP;
неуспешное перенаведение не заменяется аналитическим «успехом». В native
проверке небольшого slew после hold исправлены clock/scan/slew ошибки
закреплённой сборки; подтверждения приведены в
[SPACECRAFT_MISSION.md](../../docs/scenarios/spacecraft/SPACECRAFT_MISSION.md).
Там же описаны 24-точечный обзор, явное удержание между наведением и экспозицией
и запуск `--operation plan_survey`. События и локальный пересчёт:
[SPACECRAFT_EVENTS.md](../../docs/scenarios/spacecraft/SPACECRAFT_EVENTS.md). Полная годовая физическая
программа ещё требует отдельной проверки.

Исполняемый пример `python tutorials/spacecraft/11_spacecraft_spectral_survey.py`
сравнивает два порядка, проверяет 24 экспозиции через SOAP, сохраняет проект
и повторно проверяет блок после переноса. Дисковый cache позволяет продолжать
поиск по подтверждённым артефактам; финальные прогоны выполняются заново.
Для повторного использования калибровочной цепочки:
`python tutorials/spacecraft/10_spacecraft_calibration.py --reuse-block`.
