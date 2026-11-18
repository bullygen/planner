"""Availability of optional installed models, without importing them at core startup."""

from importlib import import_module, util

from planner.errors import PlannerError

BUILTIN_MODULES = ('scipy', 'matplotlib', 'pymoo', 'astropy', 'skimage', 'psutil',
                   'astropy_healpix', 'gds', 'soap_adapter')


def builtin_availability():
    missing = [name for name in BUILTIN_MODULES if util.find_spec(name) is None]
    return {'status': 'disabled' if missing else 'available', 'missing_modules': missing,
            'install_extra': 'asc-mission-planner[models]'}


def require_module(name, *, extra):
    try:
        return import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name.split('.')[0] and not name.startswith(error.name + '.'):
            raise  # A broken installed provider is not a missing optional dependency.
        raise PlannerError('ENGINE_UNAVAILABLE', 'Установите зависимости выбранной операции',
                           module=name, install_extra=f'asc-mission-planner[{extra}]') from error
