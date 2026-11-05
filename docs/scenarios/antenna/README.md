# Антенная сеть

[Все разделы документации](../../README.md)

- [Антенная сеть: ICRF3, сканы и оценка ПВЗ](ANTENNAARRAY.md)
- [ПВЗ: ранг данных, prior и ошибки оценивания](EOP_ESTIMATION.md)
- [Связь с отчётом VLBI2010 и границы научной проверки](../../reference/SOURCE_BOUNDARIES.md#антенная-сеть-и-vlbi2010)
- [События и продолжение антенного плана](ANTENNA_EVENTS.md)
- [Именованные отказы антенной сети](ANTENNA_FAILURES.md)
- [Азимутальная маска горизонта](ANTENNA_HORIZON.md)
- [Состояние привода антенны внутри перенаведения](ANTENNA_MOTION.md)
- [Число доступных станций и структурный резерв](ANTENNA_NETWORK.md)
- [Графики антенных наблюдений и ошибок ПВЗ](ANTENNA_PLOTS.md)
- [Участие станций и покрытие неба](ANTENNA_QUALITY.md)
- [Оценка восстановления антенного расписания](ANTENNA_RECOVERY.md)
- [Единый результат антенной сети](ANTENNA_REPORT.md)
- [Повторные посещения источников и секторов](ANTENNA_VISITS.md)

## Запуск

```bash
mission-planner scenario antennaarray --data-root data --options '{"scan_count": 8}'
mission-planner scenario antennaarray --data-root data --project my-session --intent session.json
```

Стандартный пример планирует наблюдения по критериям расписания без генератора
научных данных. Проект, задания, расписание и журнал доступны из того же
хранилища в браузере. Для ПВЗ явно выбираются EOP/Fisher и входы полной
[ARIADNA](../../development/upstream/ariadna/README.md);
[методика оценки](EOP_ESTIMATION.md). SOAP и ресурсное ядро КА не требуются.

Для внешнего поиска: `--operation optimize --attributes search.json`;
в JSON задаются variables, generations, population, mode и compute_budget.
Оценка отказов сохранённого расписания запускается общей командой
`mission-planner run` или из интерфейса. Исходные станции/источники примера
синтетические; научная приёмка требует собственных данных и reference EOP.

[Пример иерархии](../../../tutorials/antenna/02_hierarchy.py) ·
[Физика](../../reference/PHYSICS.md).
