from planner.presets.spacecraft import soap_configuration
"""Временные данные для коротких примеров публичного SoapAdapter.

Установка остаётся общей, входные Files читаются через символическую ссылку,
а история примера удаляется вместе с временным каталогом. Фабрики не запускают
SOAP, не устанавливают и не обновляют его. Все физические входы заданы словарём soap_configuration в этом файле.
"""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from soap_adapter import SoapAdapter
from soap_adapter.paths import soap_installation_root


def sample_payload(*, interval_s=3.0):
    """Вернуть независимый учебный ввод: шаг 0.5 s, вывод 1 s, без команд."""
    payload = soap_configuration()
    payload["simulation"].update(interval=interval_s, step=0.5, output_step=1.0, input_statistics=False)
    payload["attitude_modes"] = {}
    return payload


@contextmanager
def temporary_adapter(*, with_inputs=False):
    """Выдать SoapAdapter с временной историей; with_inputs включает местные Files.

    Пути действующей установки берутся из обычных настроек адаптера. Все
    возвращённые пути результатов действительны только внутри блока with.
    """
    runtime = soap_installation_root()
    from planner.errors import error_code
    from planner.storage.layout import default_root
    from planner.plugins.twin.spacecraft.soap_storage import catalogue_root
    inputs = catalogue_root(default_root()) / "Files"
    if with_inputs and not inputs.is_dir():
        raise FileNotFoundError(f"{error_code('EXAMPLE_SOAP_INPUTS_MISSING')}: Отсутствуют научные входы SOAP: {inputs}")
    with TemporaryDirectory(prefix="soap-api-example-") as temporary:
        data_root = Path(temporary)
        if with_inputs:
            (data_root / "Files").symlink_to(inputs.resolve(), target_is_directory=True)
        yield SoapAdapter(root=runtime, data_root=data_root)


if __name__ == "__main__":
    with temporary_adapter() as adapter:
        status = adapter.status()
        print("Состояние установки:", status["state"])
        print("Файлы и библиотеки доступны:", status["runtime"]["ok"])
