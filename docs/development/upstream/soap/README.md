# Python API SoapAdapter

[Все разделы документации](../../../README.md)

SOAP подключается через Python-модуль `soap_adapter` и класс `SoapAdapter`.
Источник C++ — `https://github.com/afraerman/soap_development`; commit/tag
закреплены в `external/dependency_manifests/sources.lock.json`. Управление
сборкой, процессом и файлами принадлежит адаптеру. Планировщик передаёт
запросы `validate` и `propagate` и получает `SimulationResult`.

- [Запросы, установка и результаты](adapter/README.md).
- [Payload, команды и единицы](adapter/PAYLOAD.md).
- [Проверка адаптера и повторяемости](CERTIFICATION.md).

Сценарные plugins L3 преобразуют результаты Python-модуля в состояния,
ресурсные балансы и обратную связь планировщика. Научные генераторы
подключаются отдельно. Отсутствующие результаты не заменяются нулями.
