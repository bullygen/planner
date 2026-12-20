#!/usr/bin/env python3
"""Одна host-команда: Git по SSH внутри Podman, сборка, native checks, Quadlet.

На host нужны только Python standard library, rootless Podman и systemd user.
Ключ Git передаётся временным Podman secret только контейнеру получения исходников.
Рабочие runtime containers не имеют ни ключа, ни доступа к Podman socket.
"""

import argparse
import fcntl
import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

PYTHON_IMAGE = "docker.io/library/python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c"
SERVICE_NAMES = ("aps-web", "aps-worker", "aps-trainer")
FETCH_SCRIPT = r'''
import os, subprocess
from pathlib import Path
repo=Path('/workspace/repository')
def git(*args):
 return subprocess.check_output(['git',*args],cwd=repo if repo.exists() else '/workspace',text=True).strip()
url,branch=os.environ['APS_GIT_URL'],os.environ['APS_GIT_BRANCH']
if not repo.exists():
 subprocess.run(['git','clone','--branch',branch,'--single-branch','--',url,str(repo)],check=True)
else:
 if git('remote','get-url','origin') != url: raise RuntimeError('Другой Git origin; checkout не изменён')
 if git('status','--porcelain','--untracked-files=normal'): raise RuntimeError('Checkout имеет локальные изменения; pull отменён')
 if git('branch','--show-current') != branch: raise RuntimeError('Другая рабочая ветка; переключите её явно')
 git('pull','--ff-only','origin',branch)
Path('/workspace/revision.txt').write_text(git('rev-parse','HEAD')+'\n')
'''


def command(arguments, *, capture=False, input_bytes=None, check=True):
    """Без shell; секретные bytes идут только stdin в podman secret create."""
    print("Запуск: " + " ".join(str(x) for x in arguments[:4]), flush=True)
    result = subprocess.run([str(x) for x in arguments], input=input_bytes,
                            stdout=subprocess.PIPE if capture else None, check=check)
    return result.stdout.decode().strip() if capture else result.returncode


def save_json(path, value):
    """Атомарный deployment receipt; запись в собственном install_root."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def host_name(value):
    """Конкретное ASCII имя или IP без порта; IPv6 нормализуется со скобками.

    Launcher остаётся самостоятельным stdlib-файлом. Совместимость этого
    формата с HTTP adapter проверяется общими примерами в тестах поставки.
    """
    if not isinstance(value, str) or not value or '%' in value:
        raise ValueError("2332_DEPLOY_HOST_INVALID: Нужно конкретное имя/IP без URL, порта или wildcard")
    if ':' in value:
        address = value[1:-1] if value.startswith('[') and value.endswith(']') else value
        return f'[{ipaddress.IPv6Address(address)}]'
    if len(value) > 253 or not re.fullmatch(r'[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_.])?', value):
        raise ValueError("2332_DEPLOY_HOST_INVALID: Нужно конкретное ASCII имя/IP")
    normalized = value.lower().removesuffix('.')
    if any(not part or len(part) > 63 or part.startswith('-') or part.endswith('-')
           for part in normalized.split('.')):
        raise ValueError("2332_DEPLOY_HOST_INVALID: Некорректное имя host")
    return normalized


def validate_repository_url(value):
    """Две SSH формы Git; не принимать пустой host/path или остаток после URL."""
    try:
        if not isinstance(value, str) or not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError
        if value.startswith('ssh://'):
            parsed = urlsplit(value)
            host_name(parsed.hostname)
            if (parsed.password is not None or parsed.query or parsed.fragment or parsed.netloc.endswith(':')
                    or parsed.port is not None and not 1 <= parsed.port <= 65535):
                raise ValueError
            username, path = parsed.username, parsed.path
        else:
            if '://' in value:
                raise ValueError
            match = re.fullmatch(r'(?:(?P<user>[A-Za-z0-9_.-]+)@)?(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9_.-]+):(?P<path>.+)', value)
            if not match:
                raise ValueError
            host_name(match['host'])
            username, path = match['user'], match['path']
        if username is not None and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', username):
            raise ValueError
        if not re.fullmatch(r'[A-Za-z0-9_./~+-]+', path) or not path.strip('/'):
            raise ValueError
    except ValueError:
        raise ValueError("2338_DEPLOY_REPOSITORY_URL: repository_url: нужен SSH URL исходного репозитория без пароля") from None


def validate(config):
    """Проверить профиль до побочных эффектов; нормализация не меняет входной JSON."""
    required = ("repository_url", "branch", "deploy_key", "known_hosts", "install_root", "allowed_hosts")
    paths = ("deploy_key", "known_hosts", "install_root", "tls_certificate", "tls_key", "bootstrap_password_file")
    fields = {*required, *paths, "bind_address", "port", "allow_insecure_lan", "soap", "build_jobs", "job_limits"}
    fields.update(role + suffix for role in ("worker", "trainer", "web", "build") for suffix in ("_cpus", "_memory"))
    if not isinstance(config, dict) or any(not isinstance(key, str) for key in config):
        raise ValueError("2327_DEPLOY_CONFIG_OBJECT: Конфигурация сервера должна быть JSON object")
    if set(config) - fields:
        raise ValueError("2326_DEPLOY_CONFIG_FIELD: Неизвестные поля конфигурации: " + ", ".join(sorted(set(config) - fields)))
    config = dict(config)
    if any(not config.get(key) for key in required):
        raise ValueError("2328_DEPLOY_CONFIG_REQUIRED: Заполните repository_url, branch, deploy_key, known_hosts, install_root, allowed_hosts")
    validate_repository_url(config["repository_url"])
    branch = config["branch"]
    if (not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", branch)
            or ".." in branch or branch.endswith('.') or branch == 'HEAD'
            or any(not part or part.startswith('.') or part.endswith('.lock') for part in branch.split('/'))):
        raise ValueError("2324_DEPLOY_BRANCH_INVALID: Некорректное имя branch")
    for key in paths:
        value = config.get(key)
        if value is None or value == '':
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"2336_DEPLOY_PATH_REQUIRED: Путь {key} должен быть непустой строкой")
        if any(ord(c) < 32 or ord(c) == 127 or c in '\\"%:,' for c in value):
            raise ValueError(f"2335_DEPLOY_PATH_CHARACTER: Путь {key} содержит неподдерживаемый символ")
        try:
            path = Path(value).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            raise ValueError(f"2337_DEPLOY_PATH_RESOLUTION: Не удалось определить абсолютный путь {key}") from None
        if any(ord(c) < 32 or ord(c) == 127 or c in '\\"%:,' for c in str(path)):
            raise ValueError(f"2335_DEPLOY_PATH_CHARACTER: Путь {key} содержит неподдерживаемый символ")
        config[key] = str(path)
    for key, default in (("allow_insecure_lan", False), ("soap", True)):
        if type(config.get(key, default)) is not bool:
            raise ValueError(f"2322_DEPLOY_BOOLEAN_INVALID: {key}: используйте JSON true или false, без кавычек")
    if bool(config.get("tls_certificate")) != bool(config.get("tls_key")):
        raise ValueError("2343_DEPLOY_TLS_PAIR: Для HTTPS tls_certificate и tls_key задаются вместе")
    if not config.get("allow_insecure_lan", False) and not (config.get("tls_certificate") and config.get("tls_key")):
        raise ValueError("2344_DEPLOY_TLS_REQUIRED: Для HTTPS нужны tls_certificate и tls_key; HTTP требует явного allow_insecure_lan=true")
    if type(config.get("port", 8000)) is not int or not 1 <= config.get("port", 8000) <= 65535:
        raise ValueError("2403_SERVICE_PORT_INVALID: port должен быть целым числом в 1..65535")
    bind = config.get('bind_address', '127.0.0.1')
    try:
        if not isinstance(bind, str) or '%' in bind:
            raise ValueError()
        address = ipaddress.ip_address(bind[1:-1] if bind.startswith('[') and bind.endswith(']') else bind)
        config['bind_address'] = f'[{address}]' if address.version == 6 else str(address)
    except ValueError:
        raise ValueError("2321_DEPLOY_BIND_ADDRESS: bind_address: нужен IPv4 или IPv6 адрес без порта и zone ID") from None
    if not isinstance(config['allowed_hosts'], list) or not config['allowed_hosts']:
        raise ValueError("2320_DEPLOY_ALLOWED_HOSTS: allowed_hosts должен быть непустым JSON списком имён/IP")
    try:
        config['allowed_hosts'] = list(dict.fromkeys(host_name(host) for host in config['allowed_hosts']))
    except ValueError:
        raise ValueError("2332_DEPLOY_HOST_INVALID: allowed_hosts: нужны конкретные ASCII имена/IP без URL, порта или wildcard") from None
    for role, cpus, memory in (("worker", 4, "8G"), ("trainer", 4, "8G"), ("web", 2, "2G"), ("build", 2, "4G")):
        if type(config.get(role + "_cpus", cpus)) is not int or config.get(role + "_cpus", cpus) < 1:
            raise ValueError(f"2329_DEPLOY_CPUS_INVALID: {role}_cpus должен быть положительным целым числом")
        if not re.fullmatch(r"[1-9][0-9]*[MG]", str(config.get(role + "_memory", memory))):
            raise ValueError(f"2334_DEPLOY_MEMORY_INVALID: {role}_memory задаётся строкой с целым числом M/G")
    if type(config.get("build_jobs", 2)) is not int or not 1 <= config.get("build_jobs", 2) <= config.get("build_cpus", 2):
        raise ValueError("2325_DEPLOY_BUILD_JOBS: build_jobs должен быть положительным и не превышать build_cpus")
    limits = config.get("job_limits", {})
    allowed = {"wall_time_s", "cpu_time_s", "rss_bytes", "cpu_count", "simulator_calls", "cancel_grace_s"}
    if (not isinstance(limits, dict) or set(limits) - allowed
            or any(type(v) not in (int, float) or not 0 < v < math.inf for v in limits.values())
            or any(k in limits and int(limits[k]) != limits[k] for k in ("rss_bytes", "cpu_count", "simulator_calls"))):
        raise ValueError("2333_DEPLOY_JOB_LIMITS: job_limits содержит неизвестный или неположительный предел")
    return config


def has_accounts(data):
    if (data/'system/auth.sqlite').is_file():
        return True
    for path in (data/'aps.sqlite', data/'system/jobs.sqlite'):
        if path.is_file():
            db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)
            try:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone():
                    return db.execute('SELECT 1 FROM accounts LIMIT 1').fetchone() is not None
            finally:
                db.close()
    return False


def check_input_files(config):
    """Проверить доступность входов up до fetch/build, не печатая содержимое secrets."""
    keys = ['deploy_key', 'known_hosts']
    keys += [key for key in ('tls_certificate', 'tls_key') if config.get(key)]
    if not has_accounts(Path(config['install_root'])/'data'):
        keys.append('bootstrap_password_file')
    for key in keys:
        if not config.get(key) or not Path(config[key]).is_file():
            raise ValueError(f'2330_DEPLOY_FILE_MISSING: {key}: нужен существующий читаемый файл')
        try:
            with Path(config[key]).open('rb'):
                pass
        except OSError:
            raise ValueError(f'2331_DEPLOY_FILE_UNREADABLE: {key}: файл недоступен для чтения') from None


def build_resources(config):
    """Одинаковые настраиваемые cgroup пределы fetch/build/bootstrap/checks; swap = 0."""
    memory = config.get("build_memory", "4G")
    return [f"--memory={memory}", f"--memory-swap={memory}", "--cpu-period=100000",
            f"--cpu-quota={config.get('build_cpus', 2) * 100000}"]


def build_environment(config):
    """Количество compiler jobs отдельно от quota; native build наследует ENV."""
    jobs = config.get("build_jobs", 2)
    return ["-e", f"CMAKE_BUILD_PARALLEL_LEVEL={jobs}", "-e", f"MAKEFLAGS=-j{jobs}",
            "-e", "OMP_NUM_THREADS=1", "-e", "OPENBLAS_NUM_THREADS=1"]


@contextmanager
def secret_file(path, *, prefix="aps-deploy"):
    """Эфемерный secret удаляется после fetch, в том числе при ошибке Git."""
    name = prefix + "-" + uuid.uuid4().hex
    command(["podman", "secret", "create", name, str(path)], capture=True)
    try:
        yield name
    finally:
        command(["podman", "secret", "rm", name], capture=True, check=False)


def fetch(config, root):
    """Первичная clone и последующие pull выполняются только в setup контейнере."""
    setup = root / "setup"
    setup.mkdir(exist_ok=True)
    workspace = root / "source"
    workspace.mkdir(exist_ok=True)
    containerfile = setup / "Containerfile"
    containerfile.write_text(f"FROM {PYTHON_IMAGE}\nRUN apt-get update && apt-get install -y --no-install-recommends git openssh-client ca-certificates && rm -rf /var/lib/apt/lists/*\n")
    (setup / "fetch.py").write_text(FETCH_SCRIPT)
    image = "localhost/aps-fetcher:locked"
    command(["podman", "build", *build_resources(config), "--jobs=1", "--pull=missing", "-t", image, setup])
    for key in ("deploy_key", "known_hosts"):
        if not Path(config[key]).is_file():
            raise ValueError(f"2330_DEPLOY_FILE_MISSING: Нет файла {key}")
    with secret_file(config["deploy_key"]) as key_secret, secret_file(config["known_hosts"], prefix="aps-hostkeys") as host_secret:
        command(["podman", "run", *build_resources(config), "--rm", "--read-only", "--tmpfs", "/tmp", "--security-opt=no-new-privileges",
                 "--secret", f"{key_secret},target=deploy_key,mode=0400",
                 "--secret", f"{host_secret},target=known_hosts,mode=0400",
                 "-v", f"{workspace}:/workspace:rw,Z", "-v", f"{setup}:/setup:ro,Z",
                 "-e", f"APS_GIT_URL={config['repository_url']}", "-e", f"APS_GIT_BRANCH={config['branch']}",
                 "-e", "GIT_SSH_COMMAND=ssh -i /run/secrets/deploy_key -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/run/secrets/known_hosts",
                 image, "python", "/setup/fetch.py"])
    revision = (workspace / "revision.txt").read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", revision):
        raise ValueError("2286_BUILD_COMMIT_INVALID: Git не вернул корректный commit")
    return workspace / "repository", revision


def build(repository, revision, config):
    """Source/PyPI locks применяются в Containerfile; runtime и builder имеют одну ревизию."""
    label = revision[:12]
    images = {"builder": f"localhost/aps-builder:{label}", "runtime": f"localhost/aps-runtime:{label}"}
    for stage, image in images.items():
        command(["podman", "build", *build_resources(config), "--jobs=1", "--pull=missing", "--target", stage,
                 "--label", f"org.opencontainers.image.revision={revision}",
                 "--build-arg", f"APS_BUILD_GIT_COMMIT={revision}",
                 "--build-arg", f"PYTHON_IMAGE={PYTHON_IMAGE}", "--build-arg", f"BUILD_JOBS={config.get('build_jobs', 2)}",
                 "-t", image, repository])
    # Дальнейший запуск по image ID исключает замену тега между сборкой и активацией.
    return {key: command(["podman", "image", "inspect", image, "--format", "{{.Id}}"], capture=True) for key, image in images.items()}


def unit_text(role, image, config):
    """Rootless Quadlet: общие данные, отдельные процессы и ограничения CPU/RAM."""
    data = Path(config["install_root"]) / "data"
    soap_runtime = Path(config['install_root']) / 'external/spacecraft/soap_runtime'
    lines = ["[Unit]", f"Description=Scientific experiments: {role}", "", "[Container]", f"Image={image}",
             "Pull=never", f"ContainerName=aps-{role}", "User=10001", "Group=10001", "UserNS=keep-id:uid=10001,gid=10001",
             f'Volume="{data}:/data:rw,z"', "ReadOnly=true", "NoNewPrivileges=true", "DropCapability=all",
             f'Volume="{soap_runtime}:/opt/aps/external/spacecraft/soap_runtime:ro,z"',
             'Environment=MISSION_PLANNER_SOAP_ROOT=/opt/aps/external/spacecraft/soap_runtime',
             "Environment=MISSION_PLANNER_DATA=/data", "Environment=OMP_NUM_THREADS=1", "Environment=OPENBLAS_NUM_THREADS=1"]
    memory = config.get(role + "_memory", "2G" if role == "web" else "8G")
    cpus = config.get(role + "_cpus", 2 if role == "web" else 4)
    lines.append(f"PodmanArgs=--memory={memory} --memory-swap={memory} --cpus={cpus}")
    caps = {}
    for kind in ("worker", "trainer"):
        value = config.get(kind + "_memory", "8G")
        caps[kind] = {"rss_bytes": int(value[:-1]) * 1024 ** (2 if value[-1] == 'M' else 3),
                      "cpu_count": config.get(kind + "_cpus", 4)}
    lines.append("Environment=" + json.dumps("MISSION_PLANNER_RESOURCE_CAPS=" + json.dumps(caps, separators=(",", ":"))))
    if config.get("job_limits"):
        lines.append("Environment=" + json.dumps("MISSION_PLANNER_JOB_LIMITS=" + json.dumps(config["job_limits"], separators=(",", ":"))))
    if role == "web":
        lines += [f"PublishPort={config.get('bind_address', '127.0.0.1')}:{config.get('port', 8000)}:8000",
                  "Environment=MISSION_PLANNER_ALLOWED_HOSTS=" + ",".join(config["allowed_hosts"]),
                  "Environment=ALLOW_INSECURE_LAN=" + str(config.get("allow_insecure_lan", False)).lower()]
        command_line = "serve --host 0.0.0.0 --port 8000"
        if config.get("tls_certificate") and config.get("tls_key"):
            lines += [f'Volume="{config["tls_certificate"]}:/run/tls/cert.pem:ro,z"', f'Volume="{config["tls_key"]}:/run/tls/key.pem:ro,z"']
            command_line += " --tls-cert /run/tls/cert.pem --tls-key /run/tls/key.pem"
        lines += ["Exec=" + command_line]
    else:
        lines += ["Network=none", "Exec=worker" + (" --kind trainer" if role == "trainer" else "")]
    lines += ["", "[Service]", "Restart=on-failure", "RestartSec=5", "TimeoutStartSec=120", "TimeoutStopSec=90",
              "MemoryMax=" + memory,
              "MemorySwapMax=0", "OOMPolicy=kill",
              "CPUQuota=" + str(100 * cpus) + "%",
              "", "[Install]", "WantedBy=default.target", ""]
    return "\n".join(lines)


def control_services(action, *, check=True):
    """Команда затрагивает только три именованных сервиса этого приложения."""
    return command(["systemctl", "--user", action, *(name + ".service" for name in SERVICE_NAMES)], check=check)


def stop_services():
    """Подтвердить остановку каждой роли до изменения общих native файлов.

    stop может вернуть ошибку для ещё не установленной роли. Поэтому решение
    принимается по состоянию всех трёх units; ошибка show не игнорируется.
    """
    control_services("stop", check=False)
    for name in SERVICE_NAMES:
        state = command(["systemctl", "--user", "show", "--property=ActiveState", "--value",
                         name + ".service"], capture=True)
        if state not in ("inactive", "failed"):
            raise RuntimeError(f"2342_DEPLOY_STOP_UNCONFIRMED: Остановка {name} не подтверждена: {state!r}; native файлы не изменены")


def unit_directory():
    """Rootless Quadlet ищет units в XDG_CONFIG_HOME либо ~/.config."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "containers" / "systemd"


def read_units():
    """Снимок только собственных файлов; None означает отсутствие до активации."""
    directory = unit_directory()
    return {name + ".container": (directory / (name + ".container")).read_text()
            if (directory / (name + ".container")).exists() else None for name in SERVICE_NAMES}


def restore_units(units):
    """Вернуть снимок, удаляя только созданные данной активацией собственные units."""
    directory = unit_directory()
    directory.mkdir(parents=True, exist_ok=True)
    for name in SERVICE_NAMES:
        path = directory / (name + ".container")
        content = units[name + ".container"]
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(content)
    command(["systemctl", "--user", "daemon-reload"])


def install_units(config, image):
    """Установить три Quadlet-файла; предыдущий снимок принадлежит транзакции up."""
    directory = unit_directory()
    directory.mkdir(parents=True, exist_ok=True)
    units = {f"aps-{role}.container": unit_text(role, image, config) for role in ("web", "worker", "trainer")}
    for name, content in units.items():
        (directory / name).write_text(content)
    command(["systemctl", "--user", "daemon-reload"])
    return units


def initialize(config, images, root):
    """SOAP build и первый admin выполняются однократно/явно, не в startup web/worker."""
    data = root / "data"
    data.mkdir(exist_ok=True)
    soap_runtime = root / 'external/spacecraft/soap_runtime'
    soap_runtime.mkdir(parents=True, exist_ok=True)
    common = ["podman", "run", *build_resources(config), *build_environment(config), "--rm",
              "--userns=keep-id:uid=10001,gid=10001", "--user=10001:10001", "--network=none", "-v", f"{data}:/data:rw,z",
              '-v', f'{soap_runtime}:/opt/aps/external/spacecraft/soap_runtime:rw,z']
    if config.get("soap", True):
        # Code/staging and scientific I/O have distinct persistent volumes.
        command([*common, images["builder"], "scripts/planner/dependencies.py", "soap", "--data-root", "/data",
                 '--soap-root', '/opt/aps/external/spacecraft/soap_runtime', "--rebuild"])
    password = config.get("bootstrap_password_file")
    if not has_accounts(data):
        if not password or not Path(password).is_file():
            raise ValueError("2323_DEPLOY_BOOTSTRAP_PASSWORD: Для первой установки укажите bootstrap_password_file с паролем ≥12 символов")
        with secret_file(password, prefix="aps-bootstrap") as name:
            command([*common, "--secret", f"{name},target=bootstrap_admin_password,uid=10001,gid=10001,mode=0400",
                     images["runtime"], "bootstrap-admin", "--password-file", "/run/secrets/bootstrap_admin_password"])


def health(*, timeout=60):
    """Проверить идентичность сервиса внутри runtime container, не только status running."""
    # После rollback host/TLS берутся из старого контейнера, а не нового server.json.
    code = ("import json,os,urllib.request,ssl; from pathlib import Path; "
            + "tls=Path('/run/tls/cert.pem').is_file() and Path('/run/tls/key.pem').is_file(); "
            + "ctx=ssl._create_unverified_context() if tls else None; "
            + "host=os.environ['MISSION_PLANNER_ALLOWED_HOSTS'].split(',')[0]; "
            + "req=urllib.request.Request(('https' if tls else 'http')+'://127.0.0.1:8000/health',headers={'Host':host}); "
            + "r=json.load(urllib.request.urlopen(req,context=ctx,timeout=5)); "
            + "assert r['service']=='mission-planner' and r['status']=='ok'")
    # Проверка сертификата с именем сервера производится отдельно внешним клиентом.
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        result = subprocess.run(["podman", "exec", "aps-web", "python", "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if result.returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("2408_SERVICE_START_TIMEOUT: Сервис не прошёл локальную health проверку; смотрите journalctl --user -u aps-web")


def verify_runtime(report, repository, revision, *, planner_tree=None):
    """Match the installed planner revision and executor bytes to the fetched build inputs."""
    package = repository / 'src/app/backend'
    hashes = {path.relative_to(package).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in package.rglob('*.py') if path.is_file()}
    expected = hashlib.sha256(json.dumps(hashes, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()
    planner = report.get('planner_source', {})
    if (not hashes or not (revision or planner_tree) or report.get('schema') != 'installed-app-runtime-check-1.0' or report.get('status') != 'passed'
            or revision is not None and planner.get('git_commit') != revision
            or planner_tree is not None and planner.get('source_tree_sha256') != planner_tree or not report.get('docs_checked')
            or report.get('application_source', {}).get('source_sha256') != expected):
        raise RuntimeError("2308_CONTAINER_RUNTIME_CHECK_FAILED: Runtime image не прошёл проверку установленного приложения")


def up(config, root):
    """Сначала подготовка нового image; действующий сервис останавливается только перед активацией."""
    repository, revision = fetch(config, root)
    images = build(repository, revision, config)
    for suite in ('planner', 'app'):
        command(["podman", "run", *build_resources(config), *build_environment(config), "--rm", "--network=none",
                 images["builder"], "-I", "-m", "pytest", "-q", "-c", f"pytest-{suite}.ini",
                 "-o", "pythonpath=.", f"tests/{suite}"])
    # Отдельно проверяем установленный wheel именно в runtime без checkout,
    # сети, ключей и постоянного /data. Ошибка не останавливает старый сервис.
    runtime_check = json.loads(command([
        "podman", "run", *build_resources(config), *build_environment(config), "--rm", "--network=none",
        "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m", "--workdir", "/tmp",
        "--entrypoint", "python", images["runtime"], "-I", "/opt/aps/check_runtime.py",
        "--expected-planner-revision", revision], capture=True))
    verify_runtime(runtime_check, repository, revision)
    receipt_path = root / "deployment.json"
    previous = json.loads(receipt_path.read_text()) if receipt_path.exists() else None
    old_units = read_units()
    source_lock_sha256 = hashlib.sha256((repository / "external" / "dependency_manifests" / "sources.lock.json").read_bytes()).hexdigest()
    native_status = root / 'external/spacecraft/soap_runtime/status.json'
    old_native = json.loads(native_status.read_text()).get("active") if native_status.is_file() else None
    stop_services()
    try:
        initialize(config, images, root)
        units = install_units(config, images["runtime"])
        control_services("start")
        health()
        receipt = {"revision": revision, "images": images, "units": units, "runtime_check": runtime_check,
                   "updated_at": datetime.now(UTC).isoformat(), "source_lock_sha256": source_lock_sha256}
        if previous:
            save_json(root / "previous-deployment.json", previous)
        save_json(receipt_path, receipt)
    except BaseException as activation_error:
        print("Ошибка активации; службы останавливаются перед восстановлением установки.", file=sys.stderr)
        try:
            # start старого unit не заменяет уже работающий новый контейнер.
            # Включает также частично запущенную первую установку без receipt.
            stop_services()
            new_native = json.loads(native_status.read_text()).get("active") if native_status.is_file() else None
            if old_native and new_native != old_native:
                command(["podman", "run", *build_resources(config), *build_environment(config), "--rm", "--network=none", "--userns=keep-id:uid=10001,gid=10001", "--user=10001:10001",
                         "-v", f"{root / 'data'}:/data:rw,z",
                         '-v', f"{root / 'external/spacecraft/soap_runtime'}:/opt/aps/external/spacecraft/soap_runtime:rw,z",
                         "--entrypoint", "python", images["runtime"], "-c",
                         "from soap_adapter import SoapSimulator; SoapSimulator().rollback()"])
                if json.loads(native_status.read_text()).get("active") != old_native:
                    raise RuntimeError("2340_DEPLOY_ROLLBACK_FAILED: Native rollback не восстановил исходную установку; службы не запускаются")
            restore_units(old_units)
            if previous:
                control_services("start")
                health()
        except BaseException as rollback_error:
            # Частичный запуск старой версии тоже не должен оставить смесь ролей.
            errors = [activation_error, rollback_error]
            try:
                stop_services()
            except BaseException as stop_error:
                errors.append(stop_error)
            raise BaseExceptionGroup("2339_DEPLOY_RESTORE_FAILED: Активация и восстановление не завершены; проверьте journalctl и установку перед start", errors)
        raise
    print(json.dumps({"status": "started", "revision": revision, "runtime_image": images["runtime"], "data": str(root / "data")}, indent=2))


def main(argv=None):
    """Настройки deploy сохраняются оператором в JSON; пароль и private key остаются файлами."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("up", "start", "stop", "status", "render"))
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        profile = json.loads(args.config.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError) as error:
        parser.error(f'2661_DEPLOY_CONFIG_READ: Проверьте файл {args.config}. {error}')
    try:
        config = validate(profile)
        if args.action == 'up':
            check_input_files(config)
    except ValueError as error:
        parser.error(str(error))
    root = Path(config["install_root"])
    if args.action == "render":
        print(unit_text("web", "sha256:" + "0" * 64, config))
        return
    if os.geteuid() == 0:
        raise SystemExit("2341_DEPLOY_ROOTLESS_REQUIRED: Запускайте от выделенного непривилегированного пользователя: требуется rootless Podman")
    for executable in ("podman", "systemctl"):
        if shutil.which(executable) is None:
            raise SystemExit(f"2350_HOST_PROGRAM_MISSING: На host отсутствует {executable}")
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".deploy.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "up":
            up(config, root)
        else:
            control_services(args.action)
            if args.action == "start":
                health()


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError) as error:
        raise SystemExit(f'2660_DEPLOY_COMMAND_FAILED: Проверьте журнал служб. {error}') from None
