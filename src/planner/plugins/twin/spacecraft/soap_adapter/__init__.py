"""Keep orbit preparation independent of the installed SOAP simulator."""

__all__ = ['SoapAdapter', 'SoapAction', 'SoapSimulator', 'SoapUnavailableError']


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(name)
    from planner.runtime.engines.dependencies import require_module
    native = require_module('soap_adapter', extra='models', package='asc-soap-adapter')
    if name == 'SoapAdapter':
        from .adapter import SoapAdapter
        return SoapAdapter
    return getattr(native, name)
