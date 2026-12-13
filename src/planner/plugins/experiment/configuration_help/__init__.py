"""Контекстная справка к вложенному JSON, поверх модели и catalogue MSB.

Модули разделены по сценариям. Это UI metadata, а не второй валидатор физики:
формат объектов и инварианты по-прежнему задают MSB и соответствующий плагин.
Пути относительно ближайшего типизированного объекта; * означает один ключ
или индекс. Наличие записи не делает параметр обязательным для другого сценария.
"""


def _entries():
    """Только встроенные декларации; нет импорта Torch, SOAP или кода проекта."""
    from planner.plugins.experiment.antenna import configuration_help as antenna
    from planner.plugins.science.astrometry.metadata import calibration_help as calibration, delay_help
    from planner.plugins.experiment.configuration_help import (
        common, models, operations, preferences, scenario_operations, svlbi, training,
    )
    from planner.plugins.experiment.configuration_help.risks import failures, recovery, uncertainty
    from planner.plugins.experiment.spacecraft import configuration_help as spacecraft, propulsion_help as propulsion
    entries = [*common.entries(), *preferences.entries(), *antenna.entries(), *spacecraft.entries(), *svlbi.entries(),
               *training.entries(), *uncertainty.entries(), *models.entries(),
               *calibration.entries(), *delay_help.entries(), *propulsion.entries(), *recovery.entries(), *failures.entries(), *operations.entries(), *scenario_operations.entries()]
    entries += operations.argument_aliases(entries)
    identities = [(row["owner"], tuple(row["path"]), tuple(row["scenarios"])) for row in entries]
    if len(identities) != len(set(identities)):
        raise ValueError("Повтор пути в контекстной справке конфигурации")
    return entries
