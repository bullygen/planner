# Антенная сеть: ПВЗ

```bash
python -m scenarios.antennaarray --data-root data --options '{"scan_count": 8}'
```

Результат содержит ID проекта, задания и научные метрики. Откройте этот проект
в веб-интерфейсе, использующем тот же `data-root`. Сохраняются исходный MSB
объект, расписание, трасса приводов, синтетические задержки, covariance,
научная оценка и журнал. Учебные станции и источники помечены synthetic.

Модули по уровням:

- L1: `plugins/outer/nsga.py` и `learned.py`; вектор целей ПВЗ/запасов определён
  входным intent, без обязательной скаляризации.
- L2: `plugins/scheduler/gds_adapter.py`, физическая часть
  `antenna_callbacks.py` и независимый checker.
- L3: `plugins/twin/antenna/antennaarray.py`, `physics/antenna/antenna.py`: az/el, wrap,
  скорость/ускорение, settle, видимость на интервале, outage и число станций.
- L4: `plugins/science/astrometry/antennaarray.py`: задержки, clock RW/IRW, atmosphere,
  full covariance, WLS/Fisher/Schur и EOP uncertainty.

Этот сценарий не использует SOAP или ресурсное ядро космического аппарата.

Для собственных данных сохраните `ExperimentIntent.to_dict()` в JSON:

```bash
python -m scenarios.antennaarray --data-root data --project my-session --intent session.json
```

Параметры научного расчёта и реальные stations/ICRF3 задаются в intent;
синтетическая конфигурация не становится production изменением имени файла.
Реальные сессии/логи и reference EOP нужны для научной приёмки. Полный суточный
план и автоматическая coarse/fine декомпозиция ещё не сертифицированы.

Для L1 используйте `--operation optimize --attributes search.json`. Файл
содержит `variables`, `generations`, `population`, `mode`, `compute_budget`.
Для reliability — `--operation assess` применяется к сохранённому расписанию
через общий `mission-planner run`, поскольку исходный runner принимает intent.

Python-композиция и иерархия показаны в
[`tutorials/antenna/02_hierarchy.py`](../../tutorials/antenna/02_hierarchy.py).
Математика: [PHYSICS.md](../../docs/reference/PHYSICS.md).
