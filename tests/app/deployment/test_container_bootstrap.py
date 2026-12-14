"""A per-installation secret never becomes an argument or an account reset."""

import runpy
from pathlib import Path

import pytest

service = runpy.run_path(str(Path(__file__).resolve().parents[3] / 'deploy/container/container_service.py'))


def test_first_admin_password_is_private_and_stable(tmp_path):
    bootstrap = service['bootstrap_password']
    path = bootstrap(tmp_path, mounted=tmp_path / 'unused')
    assert path == tmp_path / 'bootstrap_admin_password'
    value = path.read_text().strip()
    assert len(value) >= 24 and path.stat().st_mode & 0o777 == 0o600
    assert bootstrap(tmp_path, mounted=tmp_path / 'unused').read_text().strip() == value
    other = tmp_path / 'other'
    other.mkdir()
    assert bootstrap(other, mounted=other / 'unused').read_text().strip() != value


def test_site_password_and_precedence(tmp_path):
    bootstrap = service['bootstrap_password']
    local = tmp_path / 'bootstrap_admin_password'
    local.write_text('configured-by-operator')
    local.chmod(0o600)
    mounted = tmp_path / 'secret'
    assert bootstrap(tmp_path, mounted=mounted) == local
    assert local.read_text() == 'configured-by-operator'
    local.chmod(0o644)
    with pytest.raises(RuntimeError, match='0600'):
        bootstrap(tmp_path, mounted=mounted)
    mounted.write_text('mounted-by-operator')
    assert bootstrap(tmp_path, mounted=mounted) == mounted
