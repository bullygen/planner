# Симуляторы космического аппарата

Публичный адаптер находится в `soap_adapter`, контракты —
в `soap_adapter.contracts`. Плагин L3 преобразует их в общий контракт
`mission_planner.ports.simulator` и подключает бюджет native-вызовов.

```python
from soap_adapter import SoapAdapter

soap = SoapAdapter(root="external/spacecraft/soap_runtime",
                      data_root="data/system/simulators/soap")
result = soap.propagate(payload, timeout_seconds=120)
```

Общие неизменяемые контракты — `SimulationStatus`, `SimulationIssue` и
`SimulationResult`. `ok=True` означает не просто код процесса 0: коннектор
проверил диагностику, структуру всех выходов и покрытие временного горизонта.
Физическое устройство SOAP, payload и эксплуатация описаны в
[`README.md`](README.md).
