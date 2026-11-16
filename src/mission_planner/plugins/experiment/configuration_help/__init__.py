"""Контекстная справка к вложенному JSON, поверх модели и catalogue MSB.

Модули разделены по сценариям. Это UI metadata, а не второй валидатор физики:
формат объектов и инварианты по-прежнему задают MSB и соответствующий плагин.
Пути относительно ближайшего типизированного объекта; * означает один ключ
или индекс. Наличие записи не делает параметр обязательным для другого сценария.
"""

from functools import lru_cache


@lru_cache(maxsize=1)
def _entries():
    """Только встроенные декларации; нет импорта Torch, SOAP или кода проекта."""
    from mission_planner.plugins.experiment.antenna import configuration_help as antenna
    from mission_planner.plugins.science.astrometry import calibration_help as calibration
    from mission_planner.plugins.science.astrometry import delay_help
    from mission_planner.plugins.experiment.configuration_help import common
    from mission_planner.plugins.experiment.configuration_help import failures
    from mission_planner.plugins.experiment.configuration_help import models
    from mission_planner.plugins.experiment.configuration_help import operations
    from mission_planner.plugins.experiment.configuration_help import preferences
    from mission_planner.plugins.experiment.spacecraft import propulsion_help as propulsion
    from mission_planner.plugins.experiment.configuration_help import recovery
    from mission_planner.plugins.experiment.configuration_help import scenario_operations
    from mission_planner.plugins.experiment.spacecraft import configuration_help as spacecraft
    from mission_planner.plugins.experiment.configuration_help import svlbi
    from mission_planner.plugins.experiment.configuration_help import training
    from mission_planner.plugins.experiment.configuration_help import uncertainty
    entries = [*common.entries(), *preferences.entries(), *antenna.entries(), *spacecraft.entries(), *svlbi.entries(),
               *training.entries(), *uncertainty.entries(), *models.entries(),
               *calibration.entries(), *delay_help.entries(), *propulsion.entries(), *recovery.entries(), *failures.entries(), *operations.entries(), *scenario_operations.entries()]
    entries += operations.argument_aliases(entries)
    identities = [(row["owner"], tuple(row["path"]), tuple(row["scenarios"])) for row in entries]
    if len(identities) != len(set(identities)):
        raise ValueError("Повтор пути в контекстной справке конфигурации")
    return entries
