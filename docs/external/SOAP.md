# SoapAdapter: динамика аппарата

`soap_adapter` — самостоятельная Python-библиотека для работы с SOAP.
Она предоставляет состояние установки, проверку входа, расчёт, историю,
повтор расчёта и обслуживание установки. Планировщик подключает её в области
`spacecraft`; прямой альтернативный путь к C++ SOAP не используется.

```python
from soap_adapter import SoapAdapter
adapter = SoapAdapter(
    root="external/spacecraft/soap_runtime",
    data_root="data/system/simulators/soap",
)
status = adapter.status()
capabilities = adapter.capabilities()
```

`status()` не запускает физическое моделирование. Для расчёта передаются
явный `payload` аппарата и, при необходимости, список `actions`:
`adapter.propagate(payload, actions=actions, timeout_seconds=...)`.
Результат описывает исполнение запроса и его выходы; ошибки не заменяются
синтетическим успешным ответом.

SOAP выполняет пакетный расчёт. Проверка последовательности может повторять
предшествующие команды; внутренний снимок интегратора для произвольного
продолжения API не обещает.

[Исходник публичного адаптера](../../external/spacecraft/soap_adapter/src/soap_adapter/adapter.py)
· [Учебные вызовы](../../tutorials/spacecraft/soap/01_status_and_install.py).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.twin.spacecraft.soap_adapter.adapter](../../src/mission_planner/plugins/twin/spacecraft/soap_adapter/adapter.py) | `SoapAdapter`, `propagation_request` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
