"""Короткое интегрирование SOAP без команд; вызов оставляет историю расчёта."""
import json
from importlib.resources import files
from soap_adapter import SoapAdapter


def propagate_example(*, timeout_seconds=15.0, adapter=None):
    """Исполнить учебный пятисекундный ввод через SoapAdapter.propagate."""
    payload = json.loads(files('soap_adapter').joinpath('examples/spectrr_short.json').read_text())
    return (adapter or SoapAdapter()).propagate(payload, timeout_seconds=timeout_seconds)


if __name__ == '__main__':
    result = propagate_example()
    print(result.status.value, [issue.code for issue in result.issues])
