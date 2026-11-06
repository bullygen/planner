# Несколько аппаратов и общий получатель данных

`study_product` описывает набор объектов, общие ресурсы и условия исследования.
`EvaluateAssetStudy` оценивает составленные задачи объектов и общие ограничения.
Состояния аппаратов задаются раздельно.

`CollectReceiverData` объединяет результаты доставки у явно заданного
получателя. Идентичность продуктов и принадлежность потоков нужны, чтобы
не считать копии данных независимыми научными измерениями.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.experiment.asset_studies](../../../src/mission_planner/plugins/experiment/asset_studies.py) | `validate_study`, `study_product`, `read_study`, `read_asset_result`, `shared_bookings`, `shared_resource_check`, `CreateAssetStudy`, `EvaluateAssetStudy` |
| [plugins.experiment.data_transport.receiver_collection](../../../src/mission_planner/plugins/experiment/data_transport/receiver_collection.py) | `combine_deliveries`, `CollectReceiverData` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
