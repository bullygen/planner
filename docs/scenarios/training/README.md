# Обучение моделей

[Все разделы документации](../../README.md)

- [Обучение движков L1/L2](TRAINING.md)
- [Все настройки учебного эксперимента и диапазоны генератора](CONFIGURATION.md)
- [Обязательные тесты: доказанные контракты и оставшиеся проверки](TESTS.md)
- [Интерфейс: датасет, losses, benchmark и реестр моделей](UI.md)
- [Состав примеров и границы informed sampling](TRAINING.md#состав-примеров-7)
- [Соответствие логических шагов операциям](TRAINING.md#соответствие-стадии-8)
- [Объём датасета, квоты и расчёт ресурсов](TRAINING.md#объем-датасета-и-ресурсы-22)
- [Active learning: критерии отбора и сравнимость прогнозов](TRAINING.md#active-learning-30)
- [Физические границы, улучшение Парето и история ошибок прогнозов](ACTIVE_LEARNING.md)
- [Состав учебного проекта и версии конфигураций](PROJECT.md)
- [Файловая структура, повтор записи и перенос проекта](PROJECT_FILES.md)
- [Паспорт датасета: состав, версии и повтор](DATASET_MANIFEST.md)
- [Задача планирования, канонический вход и учебный адаптер](INSTANCES.md)
- [Входные параметры SOAP и граница native checkpoint](../../development/upstream/soap/adapter/PAYLOAD.md#входы-аппарата-для-training-13)
- [Учитель, параметры и повторное использование планов](TEACHERS.md)
- [Раздельные L3/L4, сохранение исполнения и повтор научной оценки](EVALUATION.md)
- [Паспорта вложенных расчётов robustness и reference](ROLLOUTS.md)
- [Случайные конфигурации, ковариации и сохранение seed](RANDOMIZATION.md)
- [Параллельность, отмена и повтор SOAP](PARALLEL.md)
- [Episode, исходные данные и prefix index](EPISODES.md)
- [Быстрые и дорогие метки, источники выходов модели](LABELS.md)
- [Роли моделей, архитектура сети, masks и функции потерь](NETWORK.md)
- [Обучаемый L1: value/ranking и границы формата учебных записей](TRAINING.md#учебные-данные-l1-29)
- [Признаки графа и границы представления состояния](NETWORK.md#представление-задачи-графом-4)
- [Веса ошибок, пакеты и оптимизаторы](OPTIMIZATION.md)
- [Стадии, checkpoint и продолжение после остановки](STAGES.md)
- [Разделение train, validation, test и OOD](DATA_PARTITIONS.md)
- [Итоговый JSON обучения](TRAINING_RESULT.md)
- [Публичный JSON запрос L2: prefix, состояние, маска и fallback](INFERENCE.md)
- [Публичный JSON запрос L1: кандидаты, архив и прогнозы](OUTER_INFERENCE.md)
- [Контракт, регистрация и допуск модели](MODEL_REGISTRY.md)
- [Критерии допуска и ограничения первой версии](ADMISSION.md)
- [Семь критериев практической готовности модели](ADMISSION.md#критерии-готовности-49)
- [Рабочий цикл L1–L4, повторный repair и инженерные цели без L4](ADMISSION.md#контур-исполнения-51)
- [Отчёт о качестве L1/L2 и допуске модели](BENCHMARK_REPORT.md)
- [Проверка обучаемого L1 перед рабочим применением](L1_BENCHMARK.md)

## Запуск

Нужны закреплённые [зависимости обучения](../../deployment/DEPENDENCIES.md).
Стандартный пример использует критерии расписания, science выключена:

```bash
mission-planner scenario training --data-root data
mission-planner scenario training --data-root data --project model-study \
  --intent dataset-generator.json --training-config training.json
```

Маршрут создаёт отдельные задания dataset и train и сохраняет TrainingRun.
Четыре семейства примера разделены на train/validation/test/OOD. Benchmark,
регистрация и production promotion выполняются отдельно; успешное обучение
не означает допуска модели. Для собственного входа конфигурация обучения
обязательна; только сбор датасета запускается с `--operation dataset`.

`dataset-generator.json` содержит ScenarioGeneratorConfig, `training.json` —
архитектуру и настройки стадий. Продолжение по сохранённому объекту использует
`mission-planner run` или интерфейс с тем же checkpoint. Полный маршрут
dataset → train → benchmark → register описан в [руководстве](TRAINING.md)
и [Python-примере](../../../tutorials/training/01_training.py).
Научные labels требуют отдельно выбранного L4 и его данных.
