# Симуляторы космического аппарата

Публичный адаптер находится в `mission_planner.plugins.twin.soap_adapter`, контракты —
в `mission_planner.ports.simulator`. Плагин L3 использует этот адаптер.
Старый пакет `modules` удалён; compatibility imports не предусмотрены.

```python
from mission_planner.plugins.twin.soap_adapter import SoapSimulator

soap = SoapSimulator(auto_update=False)
result = soap.run(payload, timeout_seconds=120)
```

Общие неизменяемые контракты — `SimulationStatus`, `SimulationIssue` и
`SimulationResult`. `ok=True` означает не просто код процесса 0: коннектор
проверил диагностику, структуру всех выходов и покрытие временного горизонта.
Физическое устройство SOAP, payload и эксплуатация описаны в
[`README.md`](README.md).
