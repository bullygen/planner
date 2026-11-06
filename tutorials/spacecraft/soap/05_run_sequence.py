"""Удержание, один свободный шаг интегрирования и сканирование SOAP."""
import json
from importlib.resources import files
from soap_adapter import SoapAction, SoapAdapter


def sequence_example(*, timeout_seconds=15.0, adapter=None):
    """Удержание 0–1 s и сканирование 2–4 s с заданной угловой скоростью, rad/s."""
    payload = json.loads(files('soap_adapter').joinpath('examples/spectrr_short.json').read_text())
    actions = [SoapAction.stop(start_s=0.0, duration_s=1.0),
        SoapAction.scan(start_s=2.0, duration_s=2.0, velocity=(0.0, 0.0, 0.001))]
    return (adapter or SoapAdapter()).propagate(payload, actions=actions, timeout_seconds=timeout_seconds)


if __name__ == '__main__':
    result = sequence_example()
    print(result.status.value, [issue.code for issue in result.issues])
