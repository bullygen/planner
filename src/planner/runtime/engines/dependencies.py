"""Availability of optional installed models, without importing them at core startup."""

from importlib import import_module, util

from planner.errors import PlannerError

BUILTIN_MODULES = ('scipy', 'matplotlib', 'pymoo', 'astropy', 'skimage', 'psutil',
                   'astropy_healpix', 'gds', 'soap_adapter')


def builtin_availability():
    missing = [name for name in BUILTIN_MODULES if util.find_spec(name) is None]
    if not missing:
        return {'status': 'available'}
    return {'status': 'disabled' if {'scipy', 'astropy'}.intersection(missing) else 'partial',
            'missing_modules': missing,
            'install_extra': 'asc-mission-planner[models]'}


def require_module(name, *, extra, package=None):
    try:
        return import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name.split('.')[0] and not name.startswith(error.name + '.'):
            raise  # A broken installed provider is not a missing optional dependency.
        install = f'asc-mission-planner[{extra}]'
        raise PlannerError('ENGINE_UNAVAILABLE', f'Для выбранной операции установите {package or install}',
                           module=name, install_extra=install) from error
