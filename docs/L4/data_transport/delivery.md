# Доставка и возраст научных данных

Вход содержит получателя, потоки, каталог продуктов и записи фактического
поступления. У каждого продукта есть время формирования; срок получения
может быть задан отдельно. Получение до формирования отклоняется.

`delivery_summary` считает уникальные доставленные данные, задержки и
возраст информации. Свежие данные одного потока не обновляют другой поток.
Отсутствующая запись поступления не создаётся из пропускной способности канала.

`DataFreshnessScienceEngine` оценивает сохранённый набор данных доставки.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.data_transport.delivery_metrics](../../../src/mission_planner/plugins/science/data_transport/delivery_metrics.py) | `validate_delivery_data`, `delivery_dataset`, `read_delivery_dataset`, `delivery_summary`, `DataFreshnessScienceEngine` |
| [physics.data_transport.freshness](../../../src/mission_planner/physics/data_transport/freshness.py) | `finite_number`, `age_of_information`, `regular_sampling_capture_probability` |
| [plugins.experiment.data_transport.receiver_collection](../../../src/mission_planner/plugins/experiment/data_transport/receiver_collection.py) | `combine_deliveries`, `CollectReceiverData` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
