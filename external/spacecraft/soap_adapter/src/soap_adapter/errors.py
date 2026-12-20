"""Стабильные коды отказа контрактов, пригодные для API и русской справки."""


class SoapAdapterError(ValueError):
    """Отказ с машинным кодом, объяснением и структурированными подробностями."""

    def __init__(self, code: str, message: str, **details):
        self.code, self.message, self.details = code, message, details
        super().__init__(f"{code}: {message}")

    def to_dict(self) -> dict:
        """Вернуть безопасное представление без traceback и секретов."""
        return {"code": self.code, "message": self.message, "details": self.details}


class SoapUnavailableError(RuntimeError):
    """The selected installation cannot execute or be restored."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}")
