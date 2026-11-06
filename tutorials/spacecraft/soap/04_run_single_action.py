"""Одна команда удержания на интервале учебного расчёта SOAP."""
import json
from importlib.resources import files
from soap_adapter import SoapAction, SoapAdapter


def stop_example(*, timeout_seconds=15.0, adapter=None):
    """Удерживать ориентацию первые 3 s пятисекундного расчёта."""
    payload = json.loads(files('soap_adapter').joinpath('examples/spectrr_short.json').read_text())
    return (adapter or SoapAdapter()).propagate(payload,
        actions=[SoapAction.stop(start_s=0.0, duration_s=3.0)], timeout_seconds=timeout_seconds)


if __name__ == '__main__':
    result = stop_example()
    print(result.status.value, [issue.code for issue in result.issues])
