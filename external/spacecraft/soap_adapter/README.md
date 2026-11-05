# SOAP Python API

Самостоятельный пакет `asc-soap-adapter`; импорт `soap_adapter`. Работает без
установки планировщика. Использует C++ `afraerman/soap_development` и управляет
его runtime, входами, отменой, историей и проверками сборки.

```bash
python -m pip install .
```

```python
from soap_adapter import SoapAdapter, SoapAction

api = SoapAdapter(root="/opt/soap", data_root="/data/system/simulators/soap")
validation = api.validate(payload, native=False)
result = api.propagate(payload, timeout_seconds=60)
```

`payload` — JSON объект SOAP с явно заданными физическими входами. C++ runtime
устанавливается отдельным явным вызовом `SoapAdapter.install`; установка wheel
не запускает компилятор и не скачивает научные данные. API включает
`status`, `capabilities`, `validate`, `propagate`, `run`, `history`, `replay`,
`rollback`. Для управляющих приложений — сериализуемые `SimulatorRequest`,
`SimulationResult`, `SoapAdapterError` и callback `before_native_call` конструктора
`SoapSimulator`. Расчёт поддерживает callback отмены и wall timeout.

Подробный контракт, единицы и установка:
[руководство](../../../docs/development/upstream/soap/adapter/README.md).
