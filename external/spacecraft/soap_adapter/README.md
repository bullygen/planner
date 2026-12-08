# SOAP Python API

Пакет `asc-soap-adapter` даёт Python-доступ к динамике аппарата в C++ SOAP. Его можно установить отдельно от планировщика. Выполните команду в каталоге пакета.

```bash
python -m pip install .
```

Установите нативную модель вызовом `SoapAdapter.install` и подготовьте её научные входы. Передайте физические параметры в JSON-объекте `payload`. Сначала проверьте вход, затем выполните расчёт.

```python
from soap_adapter import SoapAdapter

api = SoapAdapter(root="/opt/soap", data_root="/data/system/simulators/soap")
validation = api.validate(payload, native=False)
if validation.ok:
    result = api.propagate(payload, timeout_seconds=60)
```

Методы `status` и `capabilities` сообщают состояние установки и доступные операции. Используйте `run` для запроса `SimulatorRequest`. Он возвращает `SimulationResult`. Для проверки истории, повтора расчёта и возврата предыдущей сборки служат `history`, `replay` и `rollback`. Управляющее приложение может обрабатывать `SoapAdapterError`, задать ограничение времени и передать функцию отмены. Чтобы учесть каждый запуск нативной модели, передайте `before_native_call` конструктору `SoapSimulator`. [Контракт, единицы и установка](../../../docs/planner/external_modules/SOAP.md)
