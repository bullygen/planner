"""Spacecraft §29: отключённая программа АЯГ, без вымышленной орбиты/каталога."""

from functools import lru_cache
from importlib.resources import files
import json

from jsonschema import Draft202012Validator

from mission_planner.errors import PlannerError


def disabled_program():
    """Независимое описание известных блокеров, пригодное для сохранения в config."""
    return {'program': 'post_cryo_agn_svlbi', 'enabled': False,
            'blockers': ['target_catalog_missing', 'post_cryo_orbit_missing']}


@lru_cache(maxsize=1)
def _validator():
    """Машиночитаемая схема входит в установленный пакет и читается один раз."""
    document = files('mission_planner.scenarios').joinpath('schemas/spacecraft-post-cryo-1.0.json')
    schema = json.loads(document.read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_post_cryo(configuration):
    """Проверить выключенное состояние до L2/L3; отсутствие поля тоже означает disabled.

    Даже две непустые ссылки не включают научную программу: манёвр и новая
    орбита не определены контрактом. Чужие поля и ложные блокеры не игнорируются.
    """
    if 'post_cryo' not in configuration:
        return disabled_program()
    program = configuration['post_cryo']
    if isinstance(program, dict) and program.get('enabled') is True:
        raise PlannerError('POST_CRYO_DISABLED', 'Посткриогенная программа отключена: нужны определённые каталог АЯГ, манёвр и новая орбита')
    errors = list(_validator().iter_errors(program))
    if errors:
        raise PlannerError('POST_CRYO_CONFIG_INVALID', 'Нужен контракт отключённой post_cryo программы',
                           paths=[list(error.absolute_path) for error in errors])
    return disabled_program()
