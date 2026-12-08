"""The installable numerical API cannot depend on application transports or services."""
import tomllib
from pathlib import Path


def test_core_distribution_does_not_require_server_or_models():
    from importlib import metadata
    from packaging.requirements import Requirement
    distribution = metadata.distribution('asc-mission-planner')
    requirements = [Requirement(value) for value in distribution.requires or []]
    names = {item.name for item in requirements if item.marker is None or item.marker.evaluate({'extra': ''})}
    assert not names & {'fastapi', 'uvicorn', 'argon2-cffi', 'torch', 'asc-gds', 'asc-soap-adapter', 'astropy'}
    assert 'models' in distribution.metadata.get_all('Provides-Extra')
    source = Path('src/app')
    assert (source / 'backend/__init__.py').is_file()
    assert not (source / 'aps_app').exists(), 'The checkout should expose only one backend tree'
    app = tomllib.loads((source / 'pyproject.toml').read_text())
    planner = tomllib.loads(Path('pyproject.toml').read_text())['project']
    required = next(Requirement(value) for value in app['project']['dependencies']
                    if Requirement(value).name == 'asc-mission-planner')
    assert str(required.specifier) == '==' + planner['version']
    assert '0.1.0' not in required.specifier, 'The previous wheel does not provide World.draft or numbered errors'
