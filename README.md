# Планирование научных наблюдений

Соберите наблюдательную программу в Python или конструкторе APS. Укажите носители, приёмники, источники и длительности экспозиций. Планировщик построит расписание. Физические модели рассчитают исполнение и измерения. В календаре можно сопоставить научный результат с конкретным сканом.

- [Python API и первый опыт](docs/planner/architecture/API.md)
- [Девять сценариев с полным исходным кодом](docs/planner/experiment/scenarios/README.md)
- [Работа с конструктором и IDE](docs/app/README.md)
- [Все туториалы](docs/planner/TUTORIALS.md)
- [Подключение внешнего модуля L1–L5](docs/planner/architecture/EXTENSIONS.md)
- [Установка приложения в контейнере](docs/app/deployment/CONTAINER.md) и [установка библиотеки planner](docs/planner/deployment/LIBRARY.md)
- [Состояние приложения](docs/app/PROGRESS.md) и [ручная проверка](docs/agents/goal/CURRENT.md)

Пример пользовательской операции:

```bash
python tutorials/antenna/18_plugin_example.py
```

Отправка сохранённого входа в очередь:

```bash
mission-planner scenario my-experiment --intent input.json --operation evaluate --data-root build/aps
```

Python, CLI и приложение используют объекты и операции MSB. SoapAdapter вызывает SOAP для динамики аппарата. ARIADNA рассчитывает задержки РСДБ. Исходники находятся в `src` и `external`, данные в `data`, примеры в `tutorials`. [Руководство planner](docs/planner/README.md), [Внешние библиотеки](docs/planner/external_modules/README.md)
