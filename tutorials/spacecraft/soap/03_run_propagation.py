from planner.presets.spacecraft import soap_configuration
"""Короткое интегрирование SOAP без команд; вызов оставляет историю расчёта."""

from soap_adapter import SoapAdapter


def propagate_example(*, timeout_seconds=15.0, adapter=None):
    """Исполнить учебный пятисекундный ввод через SoapAdapter.propagate."""
    payload = soap_configuration()
    return (adapter or SoapAdapter()).propagate(payload, timeout_seconds=timeout_seconds)


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, help="Каталог SOAP с Files и историей запусков")
    args = parser.parse_args()
    result = propagate_example(adapter=SoapAdapter(data_root=args.data_root))
    print(result.status.value, [issue.code for issue in result.issues])
    if not result.ok:
        print("1825_SOAP_ADAPTER_FAILED: Проверьте сообщения SOAP для этого запуска", file=sys.stderr)
        raise SystemExit(1)
