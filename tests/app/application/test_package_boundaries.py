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
    app = tomllib.loads(Path('src/app/pyproject.toml').read_text())
    assert 'asc-mission-planner==0.1.0' in app['project']['dependencies']
