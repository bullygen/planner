"""Состояние установки SOAP через публичный адаптер, без установки и сети."""

from soap_adapter import SoapAdapter


def installation_status(*, adapter=None):
    """Вернуть состояние установки и доступность её библиотек; расчёт не запускается."""
    return (adapter or SoapAdapter()).status()


if __name__ == "__main__":
    status = installation_status()
    print("Состояние:", status["state"])
    print("Исполняемые файлы доступны:", status["runtime"]["ok"])
