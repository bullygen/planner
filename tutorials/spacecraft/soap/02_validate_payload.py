from planner.presets.spacecraft import soap_configuration
"""Проверка учебного ввода SOAP; импорт файла не запускает вычисление."""

from soap_adapter import SoapAdapter


def validate_example(*, native=True, adapter=None):
    """Проверить JSON из комплекта адаптера; native=True вызывает проверку SOAP."""
    payload = soap_configuration()
    return (adapter or SoapAdapter()).validate(payload, native=native)


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, help="Каталог SOAP с Files и историей запусков")
    args = parser.parse_args()
    result = validate_example(adapter=SoapAdapter(data_root=args.data_root))
    print(result.status.value, [issue.code for issue in result.issues])
    if not result.ok:
        print("1825_SOAP_ADAPTER_FAILED: Проверьте сообщения SOAP для этого запуска", file=sys.stderr)
        raise SystemExit(1)
