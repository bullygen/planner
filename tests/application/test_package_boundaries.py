"""The installable numerical API cannot depend on application transports or services."""

import ast
import tomllib
from pathlib import Path


def test_core_has_no_server_imports_or_web_assets():
    root = Path('src/planner')
    forbidden = {'aps_app', 'app', 'fastapi', 'uvicorn'}
    for path in [*root.rglob('*.py'), *Path('tutorials').rglob('*.py')]:
        for node in ast.walk(ast.parse(path.read_text())):
            names = ([item.name for item in node.names] if isinstance(node, ast.Import)
                     else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
            assert not any(name.split('.')[0] in forbidden for name in names), str(path)
    assert not list(root.rglob('*.js'))
    assert not list(root.rglob('*.html'))
    assert {path.name for path in Path('src').iterdir()} == {'app', 'planner'}


def test_core_distribution_does_not_require_server_or_models():
    config = tomllib.loads(Path('pyproject.toml').read_text())
    names = {item.split('==')[0] for item in config['project']['dependencies']}
    assert not names & {'fastapi', 'uvicorn', 'argon2-cffi', 'torch', 'asc-gds', 'asc-soap-adapter', 'astropy'}
    assert 'models' in config['project']['optional-dependencies']
    app = tomllib.loads(Path('src/app/pyproject.toml').read_text())
    assert 'asc-mission-planner==0.1.0' in app['project']['dependencies']
