"""The installable numerical API cannot depend on application transports or services."""
import tomllib
from pathlib import Path


def test_core_distribution_does_not_require_server_or_models():
    config = tomllib.loads(Path('pyproject.toml').read_text())
    names = {item.split('==')[0] for item in config['project']['dependencies']}
    assert not names & {'fastapi', 'uvicorn', 'argon2-cffi', 'torch', 'asc-gds', 'asc-soap-adapter', 'astropy'}
    assert 'models' in config['project']['optional-dependencies']
    app = tomllib.loads(Path('src/app/pyproject.toml').read_text())
    assert 'asc-mission-planner==0.1.0' in app['project']['dependencies']
