"""Ошибки server.json отсекаются до Podman, записи units и остановки служб."""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

SPEC = importlib.util.spec_from_file_location('aps_deploy_config', Path(__file__).parents[3] / 'deploy/profiles/deploy.py')
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


def profile(tmp_path):
    """validate/render не требуют установленного сервера."""
    return {'repository_url': 'git@example.org:org/repo.git', 'branch': 'main',
            'deploy_key': str(tmp_path / 'key'), 'known_hosts': str(tmp_path / 'hosts'),
            'install_root': str(tmp_path / 'install'), 'bootstrap_password_file': str(tmp_path / 'password'),
            'allowed_hosts': ['planner.example.org'], 'allow_insecure_lan': True}


@pytest.mark.parametrize('key,value,message', [
    ('allow_insecure_lan', 'false', 'allow_insecure_lan'),
    ('soap', 0, 'soap'), ('allow_insecure_lan', None, 'allow_insecure_lan'),
    ('allowed_hosts', 'planner.example.org', 'allowed_hosts'), ('allowed_hosts', [None], 'allowed_hosts'),
    ('allowed_hosts', ['planner.example.org:8000'], 'allowed_hosts'),
    ('allowed_hosts', ['*.example.org'], 'allowed_hosts'), ('allowed_hosts', ['host\nExec=wrong'], 'allowed_hosts'),
    ('allowed_hosts', ['a..b'], 'allowed_hosts'), ('allowed_hosts', ['[bad:ipv6]'], 'allowed_hosts'),
    ('allowed_hosts', ['[::1]%lo'], 'allowed_hosts'),
    ('bind_address', '127.0.0.1\nExec=wrong', 'bind_address'), ('bind_address', 'localhost', 'bind_address'),
    ('bind_address', '[::1]:8000', 'bind_address'), ('bind_address', '::1%lo', 'bind_address'),
    ('bind_address', None, 'bind_address'), ('bind_address', '999.0.0.1', 'bind_address'),
    ('port', '8000', 'port'), ('port', True, 'port'), ('port', 8000.5, 'port'), ('port', 0, 'port'),
    ('port', 65536, 'port'), ('worker_cpus', True, 'worker_cpus'), ('build_jobs', 3, 'build_jobs'),
    ('worker_memory', '0G', 'worker_memory'), ('trainer_memory', '8g', 'trainer_memory'),
    ('deploy_key', 12, 'deploy_key'), ('install_root', ' ', 'install_root'),
    ('deploy_key', '/tmp/key\x00bad', 'deploy_key'), ('tls_key', '/tmp/key', 'HTTPS'),
    ('deploy_key', '/tmp/key\\n', 'deploy_key'), ('known_hosts', '/tmp/x\tbad', 'known_hosts'),
    ('worker_memroy', '1G', 'worker_memroy'), ('job_limits', {'wall_time_s': float('nan')}, 'job_limits'),
    ('job_limits', {'rss_bytes': True}, 'job_limits'), ('job_limits', {'cpu_count': 1.2}, 'job_limits'),
    ('job_limits', {'unknown': 1}, 'job_limits'), ('job_limits', [], 'job_limits'),
])
def test_bad_profile_has_a_field_error_without_mutating_input(tmp_path, key, value, message):
    config = profile(tmp_path) | {key: value}
    original = json.dumps(config, sort_keys=True)
    with pytest.raises(ValueError, match=r'^\d{4}_[A-Z_]+: .*' + message):
        deploy.validate(config)
    assert json.dumps(config, sort_keys=True) == original


@pytest.mark.parametrize('value', [[], None, 'server.json'])
def test_profile_must_be_an_object(value):
    with pytest.raises(ValueError, match=r'^\d{4}_DEPLOY_CONFIG_OBJECT: .*JSON object'):
        deploy.validate(value)


def test_unreadable_profile_is_reported_without_contents(tmp_path, capsys):
    path = tmp_path / 'server.json'
    path.write_text('broken secret')
    with pytest.raises(SystemExit) as exc:
        deploy.main(['up', '--config', str(path)])
    message = capsys.readouterr().err
    assert exc.value.code == 2 and '2661_DEPLOY_CONFIG_READ' in message and 'secret' not in message


@pytest.mark.parametrize('url', ['ssh://', 'ssh:///repo.git', 'ssh://host/', 'ssh://git:password@host/repo.git',
    'ssh://git@host:0/repo.git', 'ssh://git@host:70000/repo.git', 'ssh://git@host:/repo.git',
    'ssh://git@host/repo.git?option=x', 'ssh://git@host/repo.git#ref', 'ssh://-host/repo.git',
    'git@host:org/repo.git ignored', 'git@host:repo.git\n', 'https://host/repo.git', 'file:///repo.git', 12])
def test_invalid_ssh_urls_fail_before_git(tmp_path, url):
    with pytest.raises(ValueError, match=r'^\d{4}_DEPLOY_REPOSITORY_URL: .*SSH URL'):
        deploy.validate(profile(tmp_path) | {'repository_url': url})


@pytest.mark.parametrize('url', ['git@github.com:org/repo.git', 'host:/repo.git', 'git@host:~git/repo.git',
    'ssh://git@host:2222/org/repo.git', 'ssh://host/~git/repo.git', 'ssh://git@[2001:db8::1]:2222/repo.git',
    'git@[2001:db8::1]:org/repo.git'])
def test_documented_ssh_forms_are_preserved(tmp_path, url):
    assert deploy.validate(profile(tmp_path) | {'repository_url': url})['repository_url'] == url


@pytest.mark.parametrize('branch,valid', [('main', True), ('release/1.2.3', True), ('_work', True),
    ('topic/-suffix', True), ('topic/', False), ('topic//name', False), ('topic/.hidden', False),
    ('topic.lock/name', False), ('main.lock', False), ('main.', False), ('a..b', False), ('HEAD', False)])
def test_branch_rules_match_git_without_network(tmp_path, branch, valid):
    reference = subprocess.run(['git', 'check-ref-format', '--branch', branch],
                               cwd=tmp_path, capture_output=True, check=False)
    assert (reference.returncode == 0) == valid
    if valid:
        assert deploy.validate(profile(tmp_path) | {'branch': branch})['branch'] == branch
    else:
        with pytest.raises(ValueError, match='branch'):
            deploy.validate(profile(tmp_path) | {'branch': branch})


def test_valid_profile_normalizes_addresses_and_preserves_requested_resources(tmp_path):
    config = profile(tmp_path) | {'bind_address': '2001:0DB8::1',
        'allowed_hosts': ['PLANNER.example.org.', 'planner.example.org', '[2001:0DB8::1]'],
        'worker_memory': '1024M', 'worker_cpus': 8, 'build_cpus': 4, 'build_jobs': 3,
        'job_limits': {'rss_bytes': 1024**3, 'cpu_count': 6}, 'soap': False}
    original = copy.deepcopy(config)
    normalized = deploy.validate(config)
    assert config == original
    assert normalized['allowed_hosts'] == ['planner.example.org', '[2001:db8::1]']
    web = deploy.unit_text('web', 'sha256:fixture', normalized)
    worker = deploy.unit_text('worker', 'sha256:fixture', normalized)
    assert 'PublishPort=[2001:db8::1]:8000:8000' in web
    assert 'MemoryMax=1024M' in worker and 'CPUQuota=800%' in worker
    assert normalized['job_limits'] == config['job_limits']


@pytest.mark.parametrize('key', ['deploy_key', 'known_hosts', 'bootstrap_password_file', 'tls_key', 'tls_certificate'])
def test_missing_inputs_fail_before_fetch(tmp_path, monkeypatch, capsys, key):
    config = profile(tmp_path) | {'tls_key': str(tmp_path / 'tls.key'), 'tls_certificate': str(tmp_path / 'cert.pem')}
    for field in ('deploy_key', 'known_hosts', 'bootstrap_password_file', 'tls_key', 'tls_certificate'):
        if field != key:
            Path(config[field]).write_text('private fixture contents')
    path = tmp_path / 'server.json'
    path.write_text(json.dumps(config))
    monkeypatch.setattr(deploy, 'up', lambda *_: pytest.fail('up не должен быть вызван'))
    monkeypatch.setattr(deploy, 'command', lambda *_a, **_kw: pytest.fail('Podman не должен быть вызван'))
    with pytest.raises(SystemExit) as error:
        deploy.main(['up', '--config', str(path)])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert '_DEPLOY_FILE_MISSING: ' in message
    assert key in message and 'private fixture contents' not in message and 'Traceback' not in message
    assert not Path(config['install_root']).exists()


def test_up_after_bootstrap_does_not_require_old_password_file(tmp_path):
    config = deploy.validate(profile(tmp_path))
    for key in ('deploy_key', 'known_hosts'):
        Path(config[key]).write_text('fixture')
    auth = Path(config['install_root']) / 'data/system/auth.sqlite'
    auth.parent.mkdir(parents=True)
    auth.touch()
    deploy.check_input_files(config)
    assert not Path(config['bootstrap_password_file']).exists()


def test_render_does_not_require_secret_files_or_podman(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'server.json'
    path.write_text(json.dumps(profile(tmp_path)))
    monkeypatch.setattr(deploy, 'command', lambda *_a, **_kw: pytest.fail('render не запускает команды'))
    deploy.main(['render', '--config', str(path)])
    assert 'PublishPort=127.0.0.1:8000:8000' in capsys.readouterr().out
    assert not (tmp_path / 'install').exists()


def test_malformed_json_reports_a_configuration_error(tmp_path, capsys):
    path = tmp_path / 'server.json'
    path.write_text('{')
    with pytest.raises(SystemExit) as error:
        deploy.main(['up', '--config', str(path)])
    assert error.value.code == 2
    assert 'Traceback' not in capsys.readouterr().err
