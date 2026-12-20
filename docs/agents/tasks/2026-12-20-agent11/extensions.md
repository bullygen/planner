# Расширения planner в проекте APS

[Задача](task.md) · [Общий контракт](../../../planner/architecture/EXTENSIONS.md) · [Подключение](../../../app/architecture/MCP.md)

Во всех пяти проверочных пакетах используется `planner.integration.Module` с версией контракта `1.0`. Версия учебных пакетов `0.1.0` относится к дистрибутиву. Реестр installed entry points принадлежит planner. Выбор доступной среды отделён от правки файлов. Установка расширения не входит в полномочия агента.

| Уровень и руководство | Метод и файл | Порты | Настройки примера |
|---|---|---|---|
| [L1](../../../planner/L1_optimizer/external.md) | [example-scipy-de](../../../../tutorials/optimization/07_external_optimizer.py) | `optimize` получает ExperimentIntent и variables, оценка через context.evaluate, выдаёт OptimizationResult через context.front | maxiter 0…10, popsize 5…50 |
| [L2](../../../planner/L2_scheduler/external.md) | [example-scipy-assignment](../../../../tutorials/optimization/08_external_scheduler.py) | `schedule` передаёт ExperimentIntent в solve, выход ScheduleCandidate строится через context.schedule | slots_s из 1…32 неотрицательных начал, положительный slot_duration_s, preferred_start_s по целям |
| [L3](../../../planner/L3_simulator/external.md) | [example-mujoco](../../../../tutorials/mechanics/01_mujoco_example.py) | `simulate` получает ScheduleCandidate, возвращает TwinRunResult через context.execution. Прогноз разрешён | Отдельных параметров модуля нет. Момент torque_nm задан в действиях механизма |
| [L4](../../../planner/L4_science/external.md) | [example-spectrum-observation и example-spectrum-fit](../../../../tutorials/antenna/16_external_spectrum.py) | `synthesize` берёт TwinRunResult, generate возвращает SyntheticDataset. `infer` использует его и возвращает ScienceEvaluation. Схема данных едина для обоих направлений | Вид наблюдения science_scan, seed операции, max_nfev 1…100 при оценке |
| [L5](../../../planner/L5_training/external.md) | [example-external-ppo](../../../../tutorials/antenna/15_external_ppo.py) | `train` получает ExperimentIntent и сохраняет модель. `propose` использует вход опыта и model_entry. predict выдаёт изменённое задание или расписание | steps 4…64 кратно 4, durations_s от 2 до 8 значений по 20…30 с |

## Повтор проверки

В раздельных окружениях с установленными пакетами задайте `PLANNER_PYTHON` и `APS_PYTHON`. Подставляйте L1, L2, L3, L4 и L5 последовательно. Первый запуск использует библиотеку без приложения, второй выполняется через worker APS. Файлы результатов сохраняйте в отдельном каталоге проверки.

```bash
for level in L1 L2 L3 L4 L5
do
  python3 scripts/local_check.py -- "$PLANNER_PYTHON" -I -B scripts/planner/check_provider_install.py "$level" --output "$OUT/$level-install.json"
  python3 scripts/local_check.py -- "$APS_PYTHON" -I -B scripts/app/check_provider_worker.py "$level" --output "$OUT/$level-worker.json"
done
```

В [браузерной проверке](../../../../tests/app/web/external-modules.mjs) выберите окружение с установленными пакетами. Откройте исходный проект, перейдите на схему и измените параметр. После генерации откройте Python повторно и сверьте привязки и пользовательские комментарии. В проверочном проекте восемь действий. Отдельно проверяются два поколения исходного текста с теми же объектами. Проверка несовместимого порта, неподдерживаемой версии и кода вне объявленных границ должна оставлять принятую ревизию неизменной.

Через MCP используйте поиск по урокам и установленным операциям, чтение одной версии и проверку портов. Дальше путь тот же, что в IDE. Сначала сохраните Python в личной области, затем проверьте, примените и запустите принятую программу. Установка пакета и исполнение кода при чтении описания исключены. Оценка качества физических моделей требует самостоятельных эталонов.
