"""Проверка учебного ввода SOAP; импорт файла не запускает вычисление."""
import json
from importlib.resources import files
from soap_adapter import SoapAdapter


def validate_example(*, native=True, adapter=None):
    """Проверить JSON из комплекта адаптера; native=True вызывает проверку SOAP."""
    payload = json.loads(files('soap_adapter').joinpath('examples/spectrr_short.json').read_text())
    return (adapter or SoapAdapter()).validate(payload, native=native)


if __name__ == '__main__':
    result = validate_example()
    print(result.status.value, [issue.code for issue in result.issues])
