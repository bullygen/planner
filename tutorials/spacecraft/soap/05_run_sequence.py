from planner.presets.spacecraft import soap_configuration
"""Удержание, один свободный шаг интегрирования и сканирование SOAP."""

from soap_adapter import SoapAction, SoapAdapter


def sequence_example(*, timeout_seconds=15.0, adapter=None):
    """Удержание 0–1 s и сканирование 2–4 s с заданной угловой скоростью, rad/s."""
    payload = soap_configuration()
    actions = [
        SoapAction.stop(start_s=0.0, duration_s=1.0),
        SoapAction.scan(start_s=2.0, duration_s=2.0, velocity=(0.0, 0.0, 0.001)),
    ]
    return (adapter or SoapAdapter()).propagate(payload, actions=actions, timeout_seconds=timeout_seconds)


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, help="Каталог SOAP с Files и историей запусков")
    args = parser.parse_args()
    result = sequence_example(adapter=SoapAdapter(data_root=args.data_root))
    print(result.status.value, [issue.code for issue in result.issues])
    if not result.ok:
        print("1825_SOAP_ADAPTER_FAILED: Проверьте сообщения SOAP для этого запуска", file=sys.stderr)
        raise SystemExit(1)
